"""管理员系统路由：仪表盘、系统设置、操作日志等（先占位）。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.exceptions import ok
from app.dependencies import require_admin
from app.models import User

router = APIRouter(prefix="/admin")


@router.get("/dashboard")
async def dashboard(current_user: User = Depends(require_admin), db: Session = Depends(get_db)):
    from app.services.admin_service import AdminService
    return ok(AdminService(db).dashboard())


@router.get("/settings")
async def get_settings(current_user: User = Depends(require_admin)):
    from app.services.admin_service import AdminService
    return ok(AdminService.get_settings_from_env())


@router.post("/settings")
async def update_settings(
    body: dict, current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from app.schemas import SystemSettingsReq
    from app.services.admin_service import AdminService
    req = SystemSettingsReq(**(body or {}))
    AdminService.apply_runtime_settings(req)
    return ok(message="已更新当前运行时配置")


@router.get("/users")
async def list_users(
    page: int = 1, page_size: int = 20, keyword: str = "",
    current_user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    from app.services.admin_service import AdminService
    return ok(AdminService(db).list_users(page, page_size, keyword))


@router.get("/cache/stats", summary="缓存统计")
async def cache_stats(current_user: User = Depends(require_admin)):
    """获取 LLM 缓存指标、KB 查询缓存指标（本进程 + 跨 worker 工具层口径）。"""
    from app.agent.metrics import read_tool_cache_metrics
    from app.rag.kb_query_cache import get_kb_query_cache_stats
    from app.rag.llm_cache import get_cache_metrics
    metrics = get_cache_metrics()
    metrics["kb_query_cache"] = get_kb_query_cache_stats()
    # 独立工具层口径（Redis 按日聚合、跨 worker 汇总），不混入答案层 cache_source
    metrics["tool_cache"] = read_tool_cache_metrics()
    return ok(metrics)


@router.post("/cache/clear", summary="清空缓存")
async def cache_clear(
    body: dict = None, current_user: User = Depends(require_admin),
):
    """清空 LLM 缓存（L1 Redis 精确缓存 + L2 ES 语义缓存）及 KB / FAQ 查询缓存。

    KB 查询缓存通过递增共享版本号失效（Redis 可用时对所有 worker 生效）；
    FAQ 查询缓存为各 worker 进程内缓存（默认 TTL 300s），本次清当前进程。
    """
    from app.rag.kb_query_cache import invalidate_kb_query_cache
    from app.rag.llm_cache import get_llm_cache
    from app.rag.retriever import get_query_cache
    cache = get_llm_cache()
    count = await cache.invalidate_all()
    invalidate_kb_query_cache("admin_clear")
    get_query_cache().clear()
    return ok({
        "cleared": count,
        "kb_query_cache_cleared": True,
        "faq_query_cache_cleared": True,
        "message": f"已清空 {count} 条 LLM 缓存，并清空 KB 查询缓存与 FAQ 缓存",
    })


@router.post("/cache/invalidate", summary="按商品 ID 精准失效缓存")
async def cache_invalidate(
    body: dict, current_user: User = Depends(require_admin),
):
    """按商品 ID 失效关联的 LLM 缓存。
    
    请求体: {"product_ids": [123, 456]}
    """
    product_ids = body.get("product_ids", []) if body else []
    if not product_ids:
        from app.core.exceptions import bad_request
        return bad_request("product_ids 不能为空")
    from app.rag.llm_cache import get_llm_cache
    cache = get_llm_cache()
    count = await cache.invalidate_by_product_ids([int(p) for p in product_ids])
    return ok({"cleared": count, "product_ids": product_ids})
