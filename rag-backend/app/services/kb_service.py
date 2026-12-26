"""知识库服务（最小实现：DB层CRUD + 空索引器）。后续由 RAG 模块补齐向量化。"""
from __future__ import annotations

import re
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import Request
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import BizError
from app.core.logger import logger
from app.core.utils import escape_sql_like
from app.models import KbDocument, User
from app.rag.llm_cache import invalidate_llm_cache_nowait
from app.rag.retriever import get_query_cache, invalidate_docs_cache
from app.schemas import KbDocInfo, KbDocUpdateReq, KbPreviewResp
from app.services.operation_log_service import log_operation


def _safe_filename(name: str) -> str:
    """只保留文件名本身，剥离 ../、绝对路径和 Windows 反斜杠路径。"""
    return re.split(r"[\\/]", str(name))[-1].strip()


class KbService:
    def __init__(self, db: Session):
        self.db = db
        self.upload_dir = Path(settings.UPLOAD_DIR).resolve()
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _clear_query_cache() -> None:
        """知识库内容发生变更后清空 FAQ 查询缓存 + 三层 LLM 缓存，避免返回过期答案。

        LLM 缓存（L1 Redis 精确 / L2 ES 语义）里的答案引用了 KB 内容，
        KB 变更无法按商品维度精准失效，走全量清空（KB 变更是低频管理操作，可接受）。
        """
        try:
            get_query_cache().clear()
            logger.info("知识库变更，已清空查询缓存")
        except Exception as e:  # noqa
            logger.warning(f"清空查询缓存失败: {e}")
        # kb_tool 全量文档缓存：KB 增删后必须失效，否则新文档检索不到 / 旧文档仍命中
        try:
            invalidate_docs_cache()
        except Exception as e:  # noqa
            logger.warning(f"清空全量文档缓存失败: {e}")
        invalidate_llm_cache_nowait()

    # ---------- 列表 ----------
    def list_docs(self, page: int = 1, page_size: int = 20, keyword: str = "",
                  status: Optional[str] = None):
        q = self.db.query(KbDocument)
        if keyword:
            # LIKE 通配符必须先转义，避免用户输入 '%' / '_' 被当作 SQL 通配符
            safe_keyword = f"%{escape_sql_like(keyword)}%"
            q = q.filter(KbDocument.filename.like(safe_keyword))
        if status:
            status_list = [s.strip() for s in status.split(",") if s.strip()]
            if len(status_list) == 1:
                q = q.filter(KbDocument.status == status_list[0])
            elif status_list:
                q = q.filter(KbDocument.status.in_(status_list))
        total = q.count()
        rows = (q.order_by(KbDocument.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size).all())
        return {
            "items": [KbDocInfo.model_validate(r).model_dump() for r in rows],
            "total": total, "page": page, "page_size": page_size,
        }

    # ---------- 详情 ----------
    def get_doc(self, doc_id: int) -> dict:
        doc = self.db.query(KbDocument).filter(KbDocument.id == doc_id).first()
        if not doc:
            raise BizError("文档不存在", code=40402, http_status=404)
        return KbDocInfo.model_validate(doc).model_dump()

    # ---------- 更新 ----------
    def update_doc(self, doc_id: int, req: KbDocUpdateReq) -> dict:
        doc = self.db.query(KbDocument).filter(KbDocument.id == doc_id).first()
        if not doc:
            raise BizError("文档不存在", http_status=404)

        old_tags = str(doc.tags or "")
        old_filename = str(doc.filename or "")
        new_tags = str(req.tags) if req.tags is not None else old_tags
        new_filename = str(req.filename) if req.filename else old_filename
        metadata_changed = (
            new_tags != (doc.tags or "") or new_filename != doc.filename
        )

        if metadata_changed:
            # 先原地同步 ES 的 doc_name/tags（不改向量），成功后再提交 DB：
            # 若 ES 不可达则抛错且不提交 DB，避免“DB 改了但检索仍是旧标签/旧文件名”。
            try:
                from app.rag.vector_store import get_vector_store
                get_vector_store().update_metadata_by_doc_id(
                    doc_id, filename=new_filename, tags=new_tags
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"同步 KB 检索元数据到 ES 失败 doc_id={doc_id}: {e}")
                raise BizError(f"同步检索元数据失败，未保存修改: {e}", http_status=502) from e

            if req.tags is not None:
                doc.tags = new_tags
            if req.filename:
                doc.filename = new_filename
            doc.updated_at = datetime.now()
            self.db.commit()
            self.db.refresh(doc)
            # 统一清理 FAQ 缓存 + 全量文档缓存（连带共享版本失效 KB 查询缓存）+ L1/L2 LLM 缓存
            self._clear_query_cache()
        return KbDocInfo.model_validate(doc).model_dump()

    # ---------- 上传 + 入库（向量化通过 rag 模块执行） ----------
    async def upload_and_index(self, file, tags: str, operator: User, request: Optional[Request] = None,
                               chunk_size: int = None, chunk_overlap: int = None):
        if not file or not getattr(file, "filename", None):
            raise BizError("请上传文件", code=40020)
        filename = _safe_filename(file.filename)
        if not filename:
            raise BizError("文件名无效", code=40020)
        ext = Path(filename).suffix.lower()
        if ext not in settings.ALLOWED_EXT_LIST:
            raise BizError(f"不支持的文件类型: {ext}，允许 {settings.ALLOWED_EXT_LIST}", code=40021)
        # 保存文件
        uid = uuid.uuid4().hex[:10]
        safe_name = f"{uid}_{filename}"
        save_path = self.upload_dir / safe_name
        content = await file.read()
        if len(content) > settings.MAX_UPLOAD_SIZE:
            raise BizError(f"文件过大，最大 {settings.MAX_UPLOAD_SIZE // 1024 // 1024}MB", code=40022)
        save_path.write_bytes(content)
        # 先插入 DB
        doc = KbDocument(
            filename=filename,
            file_path=str(save_path.relative_to(settings.BASE_DIR)),
            file_ext=ext,
            file_size=len(content),
            tags=tags,
            status="parsing",
            created_by=operator.id,
        )
        self.db.add(doc)
        self.db.commit()
        self.db.refresh(doc)
        log_operation(self.db, user=operator, action="kb_upload", resource=f"doc_id={doc.id} {filename}",
                      detail=f"size={len(content)}", request=request)
        # 异步执行向量化
        try:
            from app.rag.vector_store import get_vector_store
            vs = get_vector_store()
            chunks = vs.add_document(doc, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
            doc.status = "ready"
            doc.chunk_count = len(chunks)
            self.db.commit()
            self._clear_query_cache()
        except Exception as e:  # noqa
            logger.exception(f"文档向量化失败 doc_id={doc.id}: {e}")
            doc.status = "error"
            doc.error_msg = str(e)[:1000]
            self.db.commit()
        self.db.refresh(doc)
        return KbDocInfo.model_validate(doc).model_dump()

    # ---------- 删除 ----------
    def delete_doc(self, doc_id: int, operator: User, request: Optional[Request] = None) -> None:
        doc = self.db.query(KbDocument).filter(KbDocument.id == doc_id).first()
        if not doc:
            raise BizError("文档不存在", http_status=404)
        # 删除向量库
        try:
            from app.rag.vector_store import get_vector_store
            get_vector_store().delete_by_doc_id(doc_id)
        except Exception as e:  # noqa
            logger.warning(f"从向量库删除 doc_id={doc_id} 失败(可能未入库): {e}")
        # 删除物理文件
        try:
            fp = Path(settings.BASE_DIR) / doc.file_path
            if fp.exists():
                fp.unlink()
        except Exception as e:  # noqa
            logger.warning(f"删除物理文件失败: {e}")
        self.db.delete(doc)
        self.db.commit()
        self._clear_query_cache()
        log_operation(self.db, user=operator, action="kb_delete", resource=f"doc_id={doc_id} {doc.filename}",
                      request=request)

    # ---------- 按商品名匹配（管理端「关联文档」状态同步） ----------
    @staticmethod
    def _match_key(filename: str) -> str:
        """文档名归一化：与 kb_tool 的商品名归一化规则保持完全一致。"""
        from app.agent.tools.kb_tool import _clean_product_name, _norm_name
        return _norm_name(_clean_product_name(filename))

    @staticmethod
    def _doc_payload(doc: KbDocument, match_type: Optional[str]) -> dict:
        return {
            "matched": True,
            "match_type": match_type,
            "document": {
                "id": doc.id,
                "filename": doc.filename,
                "status": doc.status,
                "chunk_count": doc.chunk_count,
                "file_ext": doc.file_ext,
                "file_size": doc.file_size,
                "tags": doc.tags,
                "error_msg": doc.error_msg,
                "created_at": doc.created_at.isoformat() if doc.created_at else None,
            },
        }

    def match_by_product_name(self, name: str) -> dict:
        """按商城商品名匹配知识库文档。

        管理端商品弹窗原先只认 descriptionMd 里的 [KB_DOC_ID:n] 标记，而通过
        知识库管理页上传的文档不会写标记，导致「关联文档」一栏对有文档的商品
        也显示为空。这里按商品名做归一化匹配，把真实文档状态回给前端。

        匹配优先级：归一化完全相等 > 双向子串（短边 >=4 字符且不短于长边一半，
        与 kb_tool.kb_specs_for_products 的规则一致，避免「充电器」命中任意长名）。
        """
        from app.agent.tools.kb_tool import _norm_name
        target = (name or "").strip()
        if not target:
            raise BizError("缺少商品名", code=40020)
        tkey = _norm_name(target)
        if not tkey:
            return {"matched": False, "match_type": None, "document": None}

        rows = self.db.query(KbDocument).order_by(KbDocument.created_at.desc()).all()
        best: Optional[tuple] = None  # (len(key), doc)
        relaxed: list = []            # 放宽匹配（短名如「充电器」）的候选
        for doc in rows:
            k = self._match_key(doc.filename)
            if not k:
                continue
            if k == tkey:
                return self._doc_payload(doc, "exact")
            shorter, longer = (tkey, k) if len(tkey) <= len(k) else (k, tkey)
            if len(shorter) >= 4 and len(shorter) * 2 >= len(longer) \
                    and (tkey in k or k in tkey):
                if best is None or len(k) > best[0]:
                    best = (len(k), doc)
            elif len(shorter) >= 2 and (tkey in k or k in tkey):
                # 配件类文档名很短（如「充电宝.md」「路由器.md」），过不了上面的
                # 长度守卫；这里单独收窄，只在候选唯一时采用，避免「手机」这类
                # 短名把整类商品都匹配上
                relaxed.append((len(k), doc))
        if best:
            return self._doc_payload(best[1], "fuzzy")
        if len(relaxed) == 1:
            return self._doc_payload(relaxed[0][1], "fuzzy")
        return {"matched": False, "match_type": None, "document": None}

    def match_batch(self, names: list) -> dict:
        """批量按商品名匹配（商品列表页一次性拿整页的文档状态，避免 N+1 请求）。"""
        items = {}
        for name in (names or [])[:300]:
            key = str(name or "")
            if not key or key in items:
                continue
            try:
                items[key] = self.match_by_product_name(key)
            except Exception as e:  # noqa
                logger.warning(f"按商品名匹配文档失败 name={key}: {e}")
                items[key] = {"matched": False, "match_type": None, "document": None}
        return {"items": items}

    def stats(self) -> dict:
        total_docs = self.db.query(KbDocument).count()
        total_chunks = sum((d.chunk_count or 0) for d in self.db.query(KbDocument).all())
        by_ext = {}
        for d in self.db.query(KbDocument).all():
            by_ext[d.file_ext] = by_ext.get(d.file_ext, 0) + 1
        return {"total_docs": total_docs, "total_chunks": total_chunks, "by_ext": by_ext}

    # ---------- 文件切分预览（不落库，不上传） ----------
    async def preview_file(self, file, chunk_size: Optional[int] = None,
                           chunk_overlap: Optional[int] = None,
                           limit: int = 50) -> dict:
        if not file or not getattr(file, "filename", None):
            raise BizError("请上传文件", code=40020)
        filename = _safe_filename(file.filename)
        if not filename:
            raise BizError("文件名无效", code=40020)
        ext = Path(filename).suffix.lower()
        if ext not in settings.ALLOWED_EXT_LIST:
            raise BizError(f"不支持的文件类型: {ext}，允许 {settings.ALLOWED_EXT_LIST}", code=40021)
        # 临时保存文件内容
        content = await file.read()
        if len(content) > settings.MAX_UPLOAD_SIZE:
            raise BizError(f"文件过大，最大 {settings.MAX_UPLOAD_SIZE // 1024 // 1024}MB", code=40022)
        if not content:
            raise BizError("文件为空", code=40023)
        # 写入临时文件供 loader 读取
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(content)
            tmp_path = Path(tmp.name)
        try:
            # 构造伪 KbDocument（仅用于 _doc_load_and_split）
            pseudo_doc = KbDocument(
                id=0, filename=filename, file_path=str(tmp_path),
                file_ext=ext, tags="", status="parsing",
            )
            # 临时覆盖 chunk 配置
            saved_size, saved_overlap = settings.CHUNK_SIZE, settings.CHUNK_OVERLAP
            try:
                if chunk_size and 128 <= chunk_size <= 4096:
                    settings.CHUNK_SIZE = chunk_size
                if chunk_overlap and 0 <= chunk_overlap <= 1024:
                    settings.CHUNK_OVERLAP = chunk_overlap
                from app.rag.vector_store import _doc_load_and_split
                splits = _doc_load_and_split(pseudo_doc)
            finally:
                settings.CHUNK_SIZE, settings.CHUNK_OVERLAP = saved_size, saved_overlap
        finally:
            try:
                tmp_path.unlink()
            except Exception:
                pass

        total = len(splits)
        shown = splits[:limit]
        chunks_payload = [
            {
                "index": i,
                "content": s.page_content,
                "char_count": len(s.page_content),
                "page": s.metadata.get("page"),
            }
            for i, s in enumerate(shown)
        ]
        return KbPreviewResp(
            total_chunks=total,
            estimated_chunk_count=total,
            chunks=chunks_payload,
        ).model_dump()

    # ---------- 重新索引（已有文件） ----------
    def reindex(self, doc_id: int, operator: User,
                request: Optional[Request] = None) -> dict:
        doc = self.db.query(KbDocument).filter(KbDocument.id == doc_id).first()
        if not doc:
            raise BizError("文档不存在", code=40402, http_status=404)
        # 先清除旧向量
        try:
            from app.rag.vector_store import get_vector_store
            get_vector_store().delete_by_doc_id(doc_id)
        except Exception as e:  # noqa
            logger.warning(f"reindex 前清旧向量失败 doc_id={doc_id}: {e}")
        doc.status = "indexing"
        doc.error_msg = None
        doc.chunk_count = 0
        self.db.commit()
        # 执行向量化
        try:
            from app.rag.vector_store import get_vector_store
            vs = get_vector_store()
            chunks = vs.add_document(doc)
            doc.status = "ready"
            doc.chunk_count = len(chunks)
            doc.error_msg = None
            self.db.commit()
            self._clear_query_cache()
        except Exception as e:  # noqa
            logger.exception(f"重新向量化失败 doc_id={doc.id}: {e}")
            doc.status = "error"
            doc.error_msg = str(e)[:1000]
            self.db.commit()
        self.db.refresh(doc)
        log_operation(self.db, user=operator, action="kb_reindex",
                      resource=f"doc_id={doc.id} {doc.filename}",
                      detail=f"status={doc.status} chunks={doc.chunk_count}", request=request)
        return KbDocInfo.model_validate(doc).model_dump()

    # ---------- 列出文档 chunks（用于前端预览已入库 Chunk） ----------
    def list_chunks(self, doc_id: int, limit: int = 100) -> dict:
        doc = self.db.query(KbDocument).filter(KbDocument.id == doc_id).first()
        if not doc:
            raise BizError("文档不存在", code=40402, http_status=404)
        try:
            from app.rag.vector_store import get_vector_store
            vs = get_vector_store()
            res = vs.get_by_doc_id(doc_id)
            ids = res.get("ids", [])
            docs = res.get("documents", [])
            metas = res.get("metadatas", [])
            chunks = []
            for _id, txt, meta in zip(ids, docs, metas):
                idx = (meta or {}).get("chunk_index", 0)
                try:
                    idx = int(idx)
                except Exception:
                    idx = 0
                chunks.append({
                    "id": _id,
                    "index": idx,
                    "content": txt,
                    "char_count": len(txt or ""),
                    "page": (meta or {}).get("page"),
                })
            chunks.sort(key=lambda c: c["index"])
            return {
                "doc_id": doc_id,
                "filename": doc.filename,
                "total": len(chunks),
                "chunks": chunks[:limit],
            }
        except Exception as e:  # noqa
            logger.warning(f"读取 chunks 失败 doc_id={doc_id}: {e}")
            return {"doc_id": doc_id, "filename": doc.filename,
                    "total": 0, "chunks": []}
