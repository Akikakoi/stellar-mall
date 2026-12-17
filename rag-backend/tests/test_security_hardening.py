"""RAG 安全加固回归测试：弱密钥 fail-fast、CORS 配置、JWT exp 强校验、限流器内存清理。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from pydantic import ValidationError

import app.core.rate_limiter as rate_limiter_module
from app.config import Settings, _validate_secret_key_strength, _weak_secret_reason
from app.core.rate_limiter import MemoryRateLimiter

STRONG_MAIN = "Q7mZ2vK9pL4xN8cR5tY1wB6sF3hJ0dG2"
STRONG_ADMIN = "R8nA3wL5qM2xB7cV9tZ1yH6pK4sD0fG3"
STRONG_USER = "T5uB9mQ1zX7nC3vK8pL2wR6yH4sJ0dF1"
STRONG_SYNC = "V6wC2pN8xK4mQ9zR1tY5uL3bH7sJ0dG4"
TEST_DATABASE_URL = "mysql+pymysql://test:test@127.0.0.1:3306/stellar_mall?charset=utf8mb4"


def _base_kwargs(**overrides):
    kwargs = {
        "SECRET_KEY": STRONG_MAIN,
        "STELLAR_ADMIN_SECRET_KEY": STRONG_ADMIN,
        "STELLAR_USER_SECRET_KEY": STRONG_USER,
        "STELLAR_RAG_INTERNAL_SYNC_SECRET": STRONG_SYNC,
        "DATABASE_URL": TEST_DATABASE_URL,
    }
    kwargs.update(overrides)
    return kwargs


@pytest.mark.parametrize(
    "weak",
    [
        "",
        "short",
        "x" * 40,
        "123456",
        "password",
        "please-change-me-to-a-random-strong-string-at-least-32-chars",
        "my-secret-key-for-production-0123456789",
    ],
)
def test_weak_secret_detected(weak):
    assert _weak_secret_reason(weak) is not None


def test_strong_secrets_pass():
    for key in (STRONG_MAIN, STRONG_ADMIN, STRONG_USER, STRONG_SYNC):
        assert _weak_secret_reason(key) is None


def test_database_url_is_required_without_default(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    kwargs = _base_kwargs()
    kwargs.pop("DATABASE_URL")
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(_env_file=None, **kwargs)


def test_strict_secret_validation_raises():
    with pytest.raises(RuntimeError, match="弱密钥"):
        _validate_secret_key_strength("123456", source="unit-test", strict=True)
    _validate_secret_key_strength(STRONG_MAIN, source="unit-test", strict=True)


def test_development_settings_only_warn_on_weak_secret(caplog):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings(
            **_base_kwargs(APP_ENV="development", CORS_ALLOW_ORIGINS="*", SECRET_KEY="123456")
        )
    assert settings.IS_PRODUCTION is False
    assert any("弱密钥" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    "field",
    [
        "SECRET_KEY",
        "STELLAR_ADMIN_SECRET_KEY",
        "STELLAR_USER_SECRET_KEY",
        "STELLAR_RAG_INTERNAL_SYNC_SECRET",
    ],
)
def test_production_rejects_weak_secret(field):
    kwargs = _base_kwargs(APP_ENV="production", CORS_ALLOW_ORIGINS="https://mall.example.com")
    kwargs[field] = "123456"
    with pytest.raises(RuntimeError, match=field):
        Settings(**kwargs)


def test_production_allow_insecure_secrets_opt_out():
    settings = Settings(
        **_base_kwargs(
            APP_ENV="production",
            CORS_ALLOW_ORIGINS="https://mall.example.com",
            ALLOW_INSECURE_SECRETS=True,
            SECRET_KEY="123456",
        )
    )
    assert settings.IS_PRODUCTION is True


@pytest.mark.parametrize("origins", ["*", "", " , ", "https://mall.example.com,*"])
def test_production_rejects_wildcard_or_empty_cors(origins):
    with pytest.raises(RuntimeError, match="CORS_ALLOW_ORIGINS"):
        Settings(**_base_kwargs(APP_ENV="production", CORS_ALLOW_ORIGINS=origins))


def test_production_accepts_explicit_cors_origins():
    settings = Settings(
        **_base_kwargs(
            APP_ENV="production",
            CORS_ALLOW_ORIGINS="https://mall.example.com, https://admin.example.com",
        )
    )
    assert settings.CORS_ORIGIN_LIST == ["https://mall.example.com", "https://admin.example.com"]


def test_development_allows_wildcard_cors():
    settings = Settings(**_base_kwargs(APP_ENV="development", CORS_ALLOW_ORIGINS="*"))
    assert settings.CORS_ORIGIN_LIST == ["*"]


@pytest.fixture
def jwt_security(monkeypatch):
    import app.core.security as security

    monkeypatch.setattr(security.settings, "SECRET_KEY", STRONG_MAIN)
    monkeypatch.setattr(security.settings, "ALGORITHM", "HS256")
    monkeypatch.setattr(security.settings, "STELLAR_ADMIN_SECRET_KEY", STRONG_ADMIN)
    monkeypatch.setattr(security.settings, "STELLAR_USER_SECRET_KEY", STRONG_USER)
    return security


def test_jwt_without_exp_rejected(jwt_security):
    token = jwt.encode({"sub": "1", "type": "access"}, STRONG_MAIN, algorithm="HS256")
    assert jwt_security.decode_token(token) is None


def test_jwt_valid_token_accepted(jwt_security):
    token = jwt_security.create_access_token(42)
    claims = jwt_security.decode_token(token)
    assert claims is not None
    assert claims["sub"] == "42"
    assert claims["_src"] == "rag"


def test_jwt_expired_token_rejected(jwt_security):
    token = jwt_security.create_access_token(42, expires_delta=timedelta(seconds=-1))
    assert jwt_security.decode_token(token) is None


def test_stellar_admin_token_requires_exp(jwt_security):
    no_exp = jwt.encode({"EMP_ID": 1, "ROLE": "admin"}, STRONG_ADMIN, algorithm="HS256")
    assert jwt_security.decode_token(no_exp) is None

    with_exp = jwt.encode(
        {
            "EMP_ID": 1,
            "ROLE": "admin",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        STRONG_ADMIN,
        algorithm="HS256",
    )
    claims = jwt_security.decode_token(with_exp)
    assert claims is not None
    assert claims["_src"] == "stellar_admin"


@pytest.fixture
def fake_clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limiter_module.time, "time", lambda: now[0])
    return now


def test_memory_rate_limiter_window(fake_clock):
    limiter = MemoryRateLimiter()
    assert limiter.is_allowed("ip", 2, 60) is True
    assert limiter.is_allowed("ip", 2, 60) is True
    assert limiter.is_allowed("ip", 2, 60) is False
    fake_clock[0] += 61
    assert limiter.is_allowed("ip", 2, 60) is True


def test_memory_rate_limiter_prunes_stale_buckets(fake_clock):
    limiter = MemoryRateLimiter()
    assert limiter.is_allowed("old-ip", 5, 60) is True
    fake_clock[0] += 1000
    # 定期清理（每 256 次调用）应移除长时间不活跃的桶
    for i in range(256):
        limiter.is_allowed(f"filler-{i}", 5, 60)
    assert "old-ip" not in limiter._buckets


def test_memory_rate_limiter_bucket_count_bounded(fake_clock):
    limiter = MemoryRateLimiter(max_buckets=2)
    for i in range(50):
        fake_clock[0] += 0.001
        assert limiter.is_allowed(f"ip-{i}", 1, 60) is True
    assert len(limiter._buckets) <= 2
    assert "ip-49" in limiter._buckets
