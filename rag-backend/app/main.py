"""FastAPI 应用入口。"""
from __future__ import annotations

import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.core.database import SessionLocal, init_db
from app.core.exceptions import ok, register_exception_handlers
from app.core.logger import logger
from app.core.security import hash_password
from app.models import User, UserRole

# 同时用标准库 logging 记录关键启动日志，确保 pytest caplog 可以捕获
_seed_logger = logging.getLogger("app.main.seed")


def _seed_admin_once() -> None:
    """首次启动时创建 admin / demo 账号。

    密码策略（避免在源码里硬编码 "123456"）：
      1) 优先读环境变量 DEFAULT_ADMIN_PASSWORD / DEFAULT_DEMO_PASSWORD
      2) 若为空：用 secrets.token_urlsafe(8) 生成随机密码，打印到日志
         （运维首次启动需要从日志里拿到初始密码）
      3) 注意：日志里不会再输出 "123456" 这种弱默认密码
    """
    db = SessionLocal()
    try:
        exist = db.query(User).filter(User.username == "admin").first()
        if exist:
            logger.info("管理员账号 admin 已存在，跳过创建")
            return
        # 读取或生成 admin 密码
        admin_pwd = (os.getenv("DEFAULT_ADMIN_PASSWORD") or "").strip()
        admin_pwd_from_env = bool(admin_pwd)
        if not admin_pwd:
            admin_pwd = secrets.token_urlsafe(8)
        # 演示用户 demo：同策略
        demo_pwd = (os.getenv("DEFAULT_DEMO_PASSWORD") or "").strip()
        demo_pwd_from_env = bool(demo_pwd)
        if not demo_pwd:
            demo_pwd = secrets.token_urlsafe(8)

        admin = User(
            username="admin",
            nickname="超级管理员",
            email="admin@rag.local",
            password_hash=hash_password(admin_pwd),
            role=UserRole.ADMIN,
            is_active=True,
        )
        db.add(admin)
        demo = User(
            username="demo",
            nickname="演示用户",
            email="demo@rag.local",
            password_hash=hash_password(demo_pwd),
            role=UserRole.USER,
            is_active=True,
        )
        db.add(demo)
        db.commit()
        # 同时打 loguru.logger 和 stdlib logging：
        #   - loguru：给控制台 / 日志文件看
        #   - logging：让 pytest caplog 能可靠捕获（避免 loguru→logging 桥接配置）
        if admin_pwd_from_env:
            msg_admin = "初始化账号成功：admin 密码已通过 DEFAULT_ADMIN_PASSWORD 环境变量设置"
        else:
            msg_admin = f"初始化账号成功：admin / {admin_pwd}  （仅首次启动时输出，请妥善保存）"
        if demo_pwd_from_env:
            msg_demo = "演示账号 demo 密码已通过 DEFAULT_DEMO_PASSWORD 环境变量设置"
        else:
            msg_demo = f"演示账号 demo / {demo_pwd}  （仅首次启动时输出）"
        logger.warning(msg_admin)
        logger.warning(msg_demo)
        _seed_logger.warning(msg_admin)
        _seed_logger.warning(msg_demo)
    except Exception as e:  # noqa
        logger.warning(f"初始化种子数据失败: {e}")
        db.rollback()
    finally:
        db.close()


def _ensure_dirs() -> None:
    from pathlib import Path
    for d in [settings.UPLOAD_DIR, settings.SAMPLE_DATA_DIR]:
        Path(d).mkdir(parents=True, exist_ok=True)


def _warmup_and_seed() -> None:
    """后台线程：预热 RAG 组件 + 加载样例数据，避免阻塞 HTTP 服务监听。

    首问 29s 的根因是 Embedding 客户端、BGE Reranker、ES 客户端、Agent 图都在
    首次请求时才懒加载。这里启动后主动完成单例初始化（加载后常驻），把冷启动
    成本从用户首问挪到后台线程；任一步失败只告警，不影响首次请求自行重试。
    """
    import time
    started = time.time()
    try:
        from app.rag import vector_store, embeddings, llm, chains  # noqa
        logger.info("✅ RAG 组件预热完成 (background)")
    except Exception as e:  # noqa
        logger.warning(f"RAG 组件预热异常(首次问答会重试): {e}")

    # 1) Embedding：初始化客户端并发起一次真实请求（同时校验 Key / 维度）
    try:
        from app.rag.embeddings import get_embeddings
        get_embeddings().embed_query("预热")
        logger.info("✅ Embedding 预热完成")
    except Exception as e:  # noqa
        logger.warning(f"Embedding 预热跳过: {e}")

    # 2) Reranker：模型加载 + 一次小推理（首问最慢的环节，加载后常驻）
    try:
        from app.rag.retriever import _get_reranker
        reranker = _get_reranker()
        if reranker is not None:
            try:
                reranker.compute_score([["预热查询", "预热文档"]], batch_size=1)
            except TypeError:
                reranker.compute_score([["预热查询", "预热文档"]])
            logger.info("✅ Reranker 预热完成")
        else:
            logger.info("Reranker 未启用，跳过预热")
    except Exception as e:  # noqa
        logger.warning(f"Reranker 预热跳过: {e}")

    # 3) ES：连接 + 知识库/语义缓存索引 ensure（检索与缓存都依赖）
    try:
        from app.rag.es_client import ensure_cache_index, ensure_kb_index, get_es
        get_es()
        ensure_kb_index()
        ensure_cache_index()
        logger.info("✅ ES 连接与索引预热完成")
    except Exception as e:  # noqa
        logger.warning(f"ES 预热跳过: {e}")

    # 4) Agent 图与 LLM 客户端：首次 /api/chat 才 import graph，提前构建
    try:
        from app.agent.graph import agent_graph  # noqa
        from app.rag.llm import get_langchain_chat
        get_langchain_chat()
        logger.info("✅ Agent 图与 LLM 客户端预热完成")
    except Exception as e:  # noqa
        logger.warning(f"Agent/LLM 预热跳过: {e}")

    # 预热 LLM 缓存
    try:
        from app.rag.llm_cache import get_llm_cache
        get_llm_cache()  # 触发 Prompt Hash 初始化
        logger.info("✅ LLM 缓存模块预热完成 (background)")
    except Exception as e:  # noqa
        logger.warning(f"LLM 缓存预热跳过: {e}")

    logger.info(f"✅ 后台预热总耗时 {time.time() - started:.1f}s")

    try:
        from app.services.sample_data_loader import load_sample_data_if_empty
        load_sample_data_if_empty()
    except Exception as e:  # noqa
        logger.warning(f"样例数据加载跳过: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    import threading
    logger.info(f"⏳ 启动 [{settings.APP_NAME}] env={settings.APP_ENV}")
    _ensure_dirs()
    init_db()
    _seed_admin_once()
    # 初始化 Redis（LLM 缓存 L1）
    try:
        from app.rag.llm_cache import init_redis
        await init_redis()
    except Exception as e:
        logger.warning(f"LLM Cache Redis 初始化跳过: {e}")
    # 把较重的向量化/样例加载放到后台线程，立即开放 HTTP 端口
    threading.Thread(target=_warmup_and_seed, daemon=True).start()
    # 预热欢迎页提问示例池（真实商品 + LLM，后台执行）
    warm_task = None
    try:
        from app.services.suggestion_service import start_warmup
        warm_task = start_warmup()
    except Exception as e:
        logger.warning(f"提问示例池预热跳过: {e}")
    logger.info(f"🚀 {settings.APP_NAME} HTTP 服务已就绪: http://{settings.APP_HOST}:{settings.APP_PORT}")
    yield
    if warm_task is not None:
        warm_task.cancel()
    # 关闭 Redis
    try:
        from app.rag.llm_cache import close_redis
        await close_redis()
    except Exception:
        pass
    logger.info("👋 服务关闭")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        description="基于 LangChain + Elasticsearch + DeepSeek/通义千问 的电商商品 RAG 智能问答系统",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # CORS：来源由 CORS_ALLOW_ORIGINS 配置（逗号分隔白名单；开发默认 *）
    # 浏览器规范不允许 Allow-Origin: * 与 Allow-Credentials: true 并存，
    # 通配来源时关闭 credentials；生产环境由 Settings 强制要求显式白名单
    cors_origins = settings.CORS_ORIGIN_LIST or ["*"]
    allow_wildcard_origin = "*" in cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=not allow_wildcard_origin,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

    # 全局异常处理
    register_exception_handlers(app)

    # ---------- 根路由 / 健康检查 ----------
    @app.get("/", tags=["Root"])
    async def root():
        return ok({
            "name": settings.APP_NAME,
            "version": "1.0.0",
            "time": datetime.now().isoformat(),
            "docs": "/docs",
            "health": "/health",
        })

    def _probe_mall_mysql() -> str:
        """Mall MySQL 只读桥接探活：连上 + SELECT 1 = UP，否则 DOWN。"""
        url = getattr(settings, "MALL_BRIDGE_MYSQL_URL", "") or ""
        if not url:
            return "DOWN"
        try:
            # 优先用 pymysql driver（和 DATABASE_URL 示例 mysql+pymysql://... 一致）
            from sqlalchemy import create_engine, text
            engine = create_engine(url, pool_pre_ping=True, pool_recycle=60)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return "UP"
        except Exception:
            return "DOWN"

    def _probe_mall_redis() -> str:
        """Mall Redis 探活：PING = UP。"""
        url = getattr(settings, "MALL_BRIDGE_REDIS_URL", "") or ""
        if not url:
            return "DOWN"
        try:
            import redis as redis_lib
            client = redis_lib.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
            pong = client.ping()
            return "UP" if pong else "DOWN"
        except Exception:
            return "DOWN"

    def _probe_mall_api() -> str:
        """Mall API 探活：GET /health 返回 200 = UP。不依赖 httpx，优先 urllib 兜底。"""
        base = getattr(settings, "MALL_API_BASE_URL", "") or ""
        if not base:
            return "DOWN"
        health_url = base.rstrip("/") + "/health"
        try:
            # —— 优先 httpx（FastAPI 生态常见）——
            try:
                import httpx  # type: ignore
                with httpx.Client(timeout=3.0) as c:
                    r = c.get(health_url)
                    return "UP" if r.status_code == 200 else "DOWN"
            except ImportError:
                pass
            # —— 否则 urllib.request（标准库，一定存在）——
            import urllib.error
            import urllib.request
            req = urllib.request.Request(health_url, method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                status = getattr(resp, "status", getattr(resp, "getcode", lambda: 200)())
                return "UP" if status == 200 else "DOWN"
        except Exception:
            return "DOWN"

    @app.get("/health", tags=["Root"])
    async def health(request: Request):
        """RAG + Mall 联合健康检查（扁平 JSON 结构，方便 Prometheus 抓取/测试断言）。

        必返回字段（顶层）：
          status      : "UP" 或 "DOWN"（RAG 自身 DB 决定）
          time        : ISO 时间戳
          database    : "UP" / "DOWN"（RAG 自身主库）
          mall_mysql  : "UP" / "DOWN"（Mall 只读桥接 MySQL，未配置也返回 DOWN）
          mall_redis  : "UP" / "DOWN"（Mall Redis db=11，未配置也返回 DOWN）
          mall_api    : "UP" / "DOWN"（Mall API /health 探活，未配置也返回 DOWN）
        """
        # —— 1. RAG 自身主库探活 ——
        database_status = "DOWN"
        try:
            from sqlalchemy import text

            from app.core.database import engine
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            database_status = "UP"
        except Exception as e:  # noqa
            database_status = "DOWN"

        # —— 2. 三项 Mall 探活 ——
        mall_mysql = _probe_mall_mysql()
        mall_redis = _probe_mall_redis()
        mall_api = _probe_mall_api()

        now = datetime.now().isoformat(timespec="seconds")
        body = {
            "status": "UP" if database_status == "UP" else "DOWN",
            "time": now,
            "database": database_status,
            "mall_mysql": mall_mysql,
            "mall_redis": mall_redis,
            "mall_api": mall_api,
        }

        # —— 3. 主库 DOWN 时整体状态码 503 ——
        if body["status"] == "DOWN":
            return JSONResponse(status_code=503, content=body)
        return body

    # ---------- API 路由挂载 ----------
    from app.api import admin as admin_api
    from app.api import auth, chat, chat_bi, conversation, daily_report, embed, knowledge_base, suggestions
    from app.api import internal as internal_sync
    API_PREFIX = "/api"
    app.include_router(auth.router, prefix=API_PREFIX, tags=["认证授权"])
    app.include_router(conversation.router, prefix=API_PREFIX, tags=["会话管理"])
    app.include_router(chat.router, prefix=API_PREFIX, tags=["RAG 问答"])
    app.include_router(suggestions.router, prefix=API_PREFIX, tags=["RAG 问答"])
    app.include_router(knowledge_base.router, prefix=API_PREFIX, tags=["知识库管理(管理员)"])
    app.include_router(admin_api.router, prefix=API_PREFIX, tags=["系统管理(管理员)"])
    app.include_router(internal_sync.router, prefix=f"{API_PREFIX}/internal", tags=["Mall 内部同步桥"])
    app.include_router(daily_report.router, prefix=f"{API_PREFIX}/internal", tags=["AI 经营日报(内部)"])
    app.include_router(chat_bi.router, prefix=f"{API_PREFIX}/internal", tags=["AI 智能查数 ChatBI(内部)"])
    app.include_router(embed.router, prefix=API_PREFIX, tags=["Embedding"])

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=(settings.APP_ENV == "development"),
    )
