"""pytest 公共夹具。"""
import pytest

from app.rag.kb_query_cache import get_kb_query_cache


@pytest.fixture(autouse=True)
def _reset_kb_query_cache():
    """静态 KB 查询缓存是进程级单例，每个用例前后清空避免串味。"""
    get_kb_query_cache().reset()
    yield
    get_kb_query_cache().reset()
