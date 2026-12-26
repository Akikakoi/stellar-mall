"""应用配置，使用 pydantic-settings 从 .env 加载。"""
import re
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

# 常见弱密钥关键词（不区分大小写）——命中任一值就算弱密钥，必须打 WARNING 日志
_WEAK_KEY_PATTERNS = [
    r"change[-_ ]?me",
    r"please[-_ ]?change",
    r"secret[-_ ]?key",
    r"default[-_ ]?(secret|key)",
    r"^\*{1,8}$",
    r"^x+$",
    r"^test[-_ ]?only",
    r"^123456$",
    r"^password$",
    r"admin123",
    r"qwerty",
]
_WEAK_KEY_MIN_LEN = 24  # 低于这个长度也被认为弱


def _weak_secret_reason(secret_key: str) -> str | None:
    """返回弱密钥原因；强密钥返回 None。"""
    if not isinstance(secret_key, str):
        return f"不是字符串类型（{type(secret_key).__name__}）"
    if len(secret_key) < _WEAK_KEY_MIN_LEN:
        return f"长度仅 {len(secret_key)}，建议 >= {_WEAK_KEY_MIN_LEN}"
    for pat in _WEAK_KEY_PATTERNS:
        if re.search(pat, secret_key, flags=re.IGNORECASE):
            return f"命中弱密钥模式 /{pat}/"
    return None


def _validate_secret_key_strength(secret_key: str, source: str = "Settings", strict: bool = False) -> None:
    """校验 SECRET_KEY 的强度。

    判定条件（任一命中即弱）：
      1. 长度 < 24
      2. 命中 _WEAK_KEY_PATTERNS 中任一正则（典型占位符 / 默认值 / 常见弱口令）

    :param secret_key: 从配置或环境加载到的 SECRET_KEY 原值
    :param source: 标记来源，方便日志定位（Settings / 手动调用的 TmpSettings 等）
    :param strict: True 时弱密钥直接抛 RuntimeError（生产环境 fail-fast），
                   False 时仅打印 WARNING（开发/测试环境保持可启动）

    注：这里使用标准库 logging，而不是 loguru，以确保 pytest 的 caplog
        能可靠捕获日志记录（loguru 需要额外的 handler 才能桥接到 logging）。
    """
    import logging

    _logger = logging.getLogger("app.config")

    reason = _weak_secret_reason(secret_key)
    if not reason:
        return

    hint = (
        "请立即修改 .env / 环境变量为一个随机强字符串，"
        "例如: python -c 'import secrets; print(secrets.token_urlsafe(48))'"
    )
    if strict:
        raise RuntimeError(
            f"[{source}] SECRET_KEY 为弱密钥（{reason}），"
            f"生产环境（APP_ENV=production）禁止使用弱密钥启动；{hint}"
        )
    _logger.warning(
        "[%s] SECRET_KEY 为弱密钥（%s），%s",
        source, reason, hint,
    )



class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 系统
    APP_NAME: str = "电商RAG问答系统"
    APP_ENV: str = "development"
    # CORS 允许来源（逗号分隔）。开发默认 *（此时不携带 credentials）；生产必须显式白名单
    CORS_ALLOW_ORIGINS: str = "*"
    # 仅测试/临时演示用：生产环境默认禁止弱密钥启动，显式 true 可绕过该检查（不建议）
    ALLOW_INSECURE_SECRETS: bool = False
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    # JWT 签名密钥：必填，无默认值，须在 .env 中设置，缺失将导致启动失败
    # 生成命令：python -c "import secrets; print(secrets.token_urlsafe(48))"
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # 数据库（P3-2：SQLite 退役，与会城共用本机 MySQL stellar_mall 库，表名 stellar_rag_ 前缀）
    # 必填：无默认值，须在 .env / 环境变量中设置，避免源码携带默认数据库凭据
    DATABASE_URL: str

    # 通义千问 DashScope（仅用于 Embedding：DeepSeek 不提供 Embedding API）
    DASHSCOPE_API_KEY: str = ""
    # 业务空间专属域名（阿里云百炼「专属业务空间」sk-ws- 开头的 Key 必须走下面自定义域名）
    #   OPENAI_COMPATIBLE_BASE_URL：Embedding 的 OpenAI 兼容 endpoint（workspace Key）
    #   DASHSCOPE_BASE_URL：百炼原生 SDK / DashScopeEmbeddings endpoint（包含 /api/v1）
    #   DASHSCOPE_WORKSPACE_ID / DASHSCOPE_API_HOST：可选，排查问题时留痕
    OPENAI_COMPATIBLE_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    DASHSCOPE_BASE_URL: str = "https://dashscope.aliyuncs.com/api/v1"
    DASHSCOPE_WORKSPACE_ID: str = ""
    DASHSCOPE_API_HOST: str = "dashscope.aliyuncs.com"
    # 对话模型（LLM）Key / endpoint：留空则回退到 DASHSCOPE_API_KEY / OPENAI_COMPATIBLE_BASE_URL
    # 配置 DeepSeek 时：LLM_API_KEY=sk-xxx，LLM_BASE_URL=https://api.deepseek.com/v1
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = ""
    LLM_MODEL_NAME: str = "qwen-plus"
    LLM_TEMPERATURE: float = 0.3
    # 输出上限：2048 会让模型生成冗长回答（生成时长直接随输出 token 增长）。
    # 客服导购场景 800 足够（约 500-600 汉字），既提速又更聚焦。
    LLM_MAX_TOKENS: int = 800
    LLM_TIMEOUT_SECONDS: float = 60.0   # 单次 LLM 请求超时（秒），防止卡死拖垮整条链路
    LLM_MAX_RETRIES: int = 1            # 客户端层重试次数（不含首次调用）

    # Embedding
    EMBEDDING_MODEL_NAME: str = "BAAI/bge-large-zh-v1.5"
    EMBEDDING_DIMENSION: int = 1024
    DASHSCOPE_EMBEDDING_MODEL: str = "text-embedding-v2"

    # Elasticsearch（P2：知识库检索 + L2 语义缓存，与商城搜索共用同一 ES 实例）
    ES_URL: str = "http://127.0.0.1:9200"

    # 上传
    UPLOAD_DIR: str = "./data/uploads"
    MAX_UPLOAD_SIZE: int = 20 * 1024 * 1024
    ALLOWED_EXTENSIONS: str = ".pdf,.docx,.txt,.md,.csv"

    @property
    def ALLOWED_EXT_LIST(self) -> List[str]:
        return [e.strip().lower() for e in self.ALLOWED_EXTENSIONS.split(",") if e.strip()]

    # RAG
    # 召回条数：20 → 12。消融实验（scripts/ablation/）做过 12/8/6 三档回归：
    #   12: recall@12=0.854 MRR=0.729 nDCG@5=0.855（精排 ~8.4s）
    #    8: 0.786 / 0.656 / 0.808（~5.7s）    6: 0.678 / 0.602 / 0.756（~4.5s）
    # 砍候选省的精排时间远抵不过质量回退（RRF 第 9-12 名携带真实相关文档），
    # 维持 12；延迟优化应走精排推理本身（fp16/ONNX/GPU），而非截断候选。
    RETRIEVER_TOP_K: int = 12
    RERANK_TOP_K: int = 5
    SIMILARITY_THRESHOLD: float = 0.4    # 与 .env 实际值保持一致（默认值仅在不带 .env 的环境生效）

    # Reranker（BGE CrossEncoder 精排）
    RERANKER_ENABLED: bool = True
    RERANKER_MODEL_NAME: str = "./data/models/bge-reranker-v2-m3"
    RERANKER_DEVICE: str = "cpu"       # cpu | cuda | mps
    RERANKER_USE_FP16: bool = False    # True 只在 GPU 环境下有用
    RERANKER_BATCH_SIZE: int = 16
    # 精排最低分（normalize=True 后的 0~1 分）：默认 0 关闭，保留原候选集不变。
    # 2026-12-18 v3 检索对比：0.05 会截掉多轮歧义题 D01 的相关文档（recall -0.0125），
    # 噪声截断收益不抵召回损失，默认回退到 0；需要实验时再显式开启。
    RERANKER_MIN_SCORE: float = 0.0
    # ONNX Runtime INT8 加速：文件存在时优先加载，失败自动回退 FlagReranker
    RERANKER_ONNX_ENABLED: bool = True
    RERANKER_ONNX_MODEL_PATH: str = "./data/models/bge-reranker-v2-m3/onnx/model_quantized.onnx"
    RERANKER_MAX_LENGTH: int = 512
    # ONNX 精排按文档长度排序后的小批大小：同批长度相近，减少 padding 计算；
    # 12 候选实测 6.2s→约3.2s，分数排序与大批基本一致（详见 ablation_v3 基准）。
    RERANKER_ONNX_MICRO_BATCH: int = 2
    # 精排条件路由（仅“歧义/未被双路一致确认”的查询才精排）：
    # 当 BM25 与向量 top1 一致且 BM25 top1 相对 top2 的领先幅度超过阈值时，
    # 视为高置信清晰查询，跳过精排（直接用 RRF 排序）；其余查询照常精排。
    RERANKER_GATE_ENABLED: bool = True
    RERANKER_GATE_BM25_MARGIN_PCT: float = 12.0
    CHUNK_SIZE: int = 1024
    CHUNK_OVERLAP: int = 200

    # 缓存（旧版 _QueryCache，逐步弃用）
    QUERY_CACHE_MAXSIZE: int = 128
    # FAQ 相似度阈值。实测（text-embedding-v2）：近重复（仅礼貌语/标点差异）~0.94，
    # 真改写（怎么开发票 vs 可以开发票吗）~0.78，无关 <0.6。
    # 旧默认 0.97 高于近重复带，几乎永远命中不了；0.92 接住近重复、远离歧义带。
    QUERY_CACHE_SIM_THRESHOLD: float = 0.92
    QUERY_CACHE_TTL_SECONDS: int = 300  # FAQ 查询缓存默认 5 分钟过期

    # 静态知识库查询结果缓存（kb_search / kb_spec_compare / kb_specs_for_products）
    # 位于 KB 工具执行前：精确键命中直接跳过 embedding + ES 检索 + 精排；
    # 只缓存 KB 静态文档结果，知识库变更时由 invalidate_kb_query_cache 清空。
    KB_QUERY_CACHE_ENABLED: bool = True
    KB_QUERY_CACHE_MAXSIZE: int = 512
    KB_QUERY_CACHE_TTL_SECONDS: int = 1800

    # ============ LLM 缓存（新三层缓存架构） ============
    # 总开关
    LLM_CACHE_ENABLED: bool = True
    # L1 Redis 精确缓存
    LLM_CACHE_REDIS_ENABLED: bool = True
    # 宿主机 6380（docker-compose 映射 6380→容器 6379）；CI 单测不连真实 Redis
    LLM_CACHE_REDIS_URL: str = "redis://127.0.0.1:6380/11"
    LLM_CACHE_REDIS_TTL_ANSWER: int = 7200       # 答案缓存 TTL（秒）
    LLM_CACHE_REDIS_TTL_INTENT: int = 3600       # 意图缓存 TTL（秒）
    # L2 ES 语义缓存（接口保持同构）
    LLM_CACHE_SEMANTIC_ENABLED: bool = True
    LLM_CACHE_SEMANTIC_MAXSIZE: int = 5000        # 最大条目数
    LLM_CACHE_SEMANTIC_TTL_ANSWER: int = 7200     # 答案缓存 TTL（秒）
    LLM_CACHE_SEMANTIC_TTL_INTENT: int = 3600     # 意图缓存 TTL（秒）
    LLM_CACHE_SEMANTIC_RERANK_THRESHOLD: float = 0.90  # 本地余弦相似度命中阈值（中文标点差异大，不宜过高）
    # 证据集合完全一致、规格签名一致且否定极性一致时的放宽阈值；
    # 用于接住同义改写的 0.82~0.89 区间，不改变证据不一致候选的行为。
    LLM_CACHE_SEMANTIC_RERANK_THRESHOLD_EVIDENCE: float = 0.80
    LLM_CACHE_SEMANTIC_K: int = 5                 # 召回候选数
    # 布隆过滤（缓存穿透快速负判定）：命中 L1 前先查布隆，不存在则直接 miss
    # 注：布隆为进程内结构，进程重启后需重新写入才恢复到全量（旧进程写入的 L1 会被跳过一次后自愈）
    LLM_CACHE_BLOOM_ENABLED: bool = True
    LLM_CACHE_BLOOM_NUM_BITS: int = 65536         # 位数组长度（内存约 8KB）
    LLM_CACHE_BLOOM_NUM_HASHES: int = 7           # 哈希函数个数
    # Single-flight（缓存击穿防护）：同一查询并发 miss 时只允许一个请求调用 LLM，其余等待复用
    LLM_CACHE_SINGLE_FLIGHT_ENABLED: bool = True

    # 限流
    RATE_LIMIT_PER_MINUTE_AUTH: int = 60
    RATE_LIMIT_PER_MINUTE_CHAT: int = 15

    SAMPLE_DATA_DIR: str = "./data/sample_data"

    # Agent 智能体
    AGENT_ENABLED: bool = True
    # 多轮对话查询上下文改写（指代消解）
    QUERY_REWRITE_ENABLED: bool = True

    # MCP (Model Context Protocol) Server
    MCP_ENABLED: bool = True
    MCP_SERVER_NAME: str = "stellar-mall"

    # ========================================================================
    # 星耀商城 stellar-mall 桥接配置（RAG ↔ Mall 跨端互通关键！）
    # ========================================================================
    # 1. 共享 JWT 密钥（⚠️ 两端必须 100% 一致！）
    #    生产请替换成：python -c "import secrets; print(secrets.token_urlsafe(48))"
    #    STELLAR_ADMIN_SECRET_KEY：Mall 管理端 /admin/** 签发 token 用
    #    STELLAR_USER_SECRET_KEY：Mall C 端  /user/** 签发 token 用
    # 必填：无默认值，须在 .env 中设置（与 Mall 端 stellar.jwt.*-secret-key 完全一致），缺失将导致启动失败
    STELLAR_ADMIN_SECRET_KEY: str
    STELLAR_USER_SECRET_KEY: str

    # 2. Mall → RAG 知识库同步内部接口共享密钥
    #    （Mall 端 stellar.rag.internal-sync-secret 配置必须和这个相同）
    # 必填：无默认值，须在 .env 中设置（与 Mall 端 stellar.rag.internal-sync-secret 完全一致），缺失将导致启动失败
    STELLAR_RAG_INTERNAL_SYNC_SECRET: str

    # 3. RAG 只读桥接（给健康检查 + 后续只读业务查询用）
    #    - MALL_BRIDGE_MYSQL_URL：stellar_ro 只读账号 Pymysql URL（没配则 health mall_mysql 显示 not configured）
    #      例：mysql+pymysql://stellar_ro:<SET_VIA_ENV_STELLAR_RO_PASSWORD>@127.0.0.1:3306/stellar_mall?charset=utf8mb4
    #    - MALL_BRIDGE_REDIS_URL：商城 Redis（db=11）URL，没配则 health mall_redis 显示 not configured
    #      例：redis://127.0.0.1:6380/11
    #    - MALL_API_BASE_URL：商城 API 根地址（health mall_api 探活用 / Agent 工具调用）
    MALL_BRIDGE_MYSQL_URL: str = ""
    MALL_BRIDGE_REDIS_URL: str = ""
    MALL_API_BASE_URL: str = "http://127.0.0.1:8082"

    # Agent 工具调用 Mall Java 后端的超时/重试/熔断保护
    MALL_API_TIMEOUT_SECONDS: float = 10.0
    MALL_API_MAX_RETRIES: int = 2
    MALL_API_CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = 5
    MALL_API_CIRCUIT_BREAKER_RECOVERY_SECONDS: int = 30

    @property
    def BASE_DIR(self) -> Path:
        return Path(__file__).resolve().parent.parent

    @property
    def IS_PRODUCTION(self) -> bool:
        return (self.APP_ENV or "").strip().lower() in {"production", "prod"}

    @property
    def CORS_ORIGIN_LIST(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ALLOW_ORIGINS.split(",") if origin.strip()]

    def model_post_init(self, __context) -> None:
        """模型构建完成后的钩子：装配正式 logger + 密钥/CORS 安全校验 + DashScope Key 为空报警。"""
        # 先装配正式 logger（之前是 logger.py 里的最小 stdout 配置），再打日志
        from app.core.logger import setup_logger
        setup_logger(self)
        # —— 4 个关键密钥统一做强度检测（RAG 主 + 2 个共享 JWT + 1 个内部同步） ——
        # 生产环境默认 fail-fast，与 Java 端安全启动检查保持一致；开发/测试仅告警
        strict_secrets = self.IS_PRODUCTION and not self.ALLOW_INSECURE_SECRETS
        _validate_secret_key_strength(self.SECRET_KEY, source="Settings.SECRET_KEY", strict=strict_secrets)
        _validate_secret_key_strength(self.STELLAR_ADMIN_SECRET_KEY, source="Settings.STELLAR_ADMIN_SECRET_KEY", strict=strict_secrets)
        _validate_secret_key_strength(self.STELLAR_USER_SECRET_KEY, source="Settings.STELLAR_USER_SECRET_KEY", strict=strict_secrets)
        _validate_secret_key_strength(self.STELLAR_RAG_INTERNAL_SYNC_SECRET, source="Settings.STELLAR_RAG_INTERNAL_SYNC_SECRET", strict=strict_secrets)
        if self.IS_PRODUCTION:
            cors_origins = self.CORS_ORIGIN_LIST
            if not cors_origins or "*" in cors_origins:
                raise RuntimeError(
                    "[Settings] 生产环境 CORS_ALLOW_ORIGINS 必须显式配置具体来源域名（逗号分隔），"
                    "禁止使用 * 或留空"
                )
        from app.core.logger import logger as _logger
        if not (self.LLM_API_KEY or self.DASHSCOPE_API_KEY):
            _logger.warning(
                "[Settings] LLM_API_KEY / DASHSCOPE_API_KEY 均为空，RAG 大模型问答会失败。"
                "请在 .env 或环境变量中配置 LLM_API_KEY（对话模型）或 DASHSCOPE_API_KEY。"
            )
        if not self.DASHSCOPE_API_KEY:
            _logger.warning(
                "[Settings] DASHSCOPE_API_KEY 为空，向量化（Embedding）会失败并降级到本地 BGE。"
                "DeepSeek 不提供 Embedding API，需保留阿里云百炼 Key 用于 Embedding。"
            )


settings = Settings()  # type: ignore[call-arg]
