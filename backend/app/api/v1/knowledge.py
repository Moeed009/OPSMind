from __future__ import annotations

import hashlib
import io
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import TenantContext
from app.api.rbac import require_permission
from app.core.permissions import Permission
from app.db.enums import DocumentSource, DocumentStatus
from app.db.models.audit_log import AuditLog
from app.db.models.connection import Connection
from app.db.models.doc_chunk import DocChunk
from app.db.models.document import Document
from app.services.embeddings import embed_document_chunks
from app.services.retrieval import chunk_text
from app.services.supabase_storage import (
    StorageUploadError,
    delete_knowledge_doc_from_supabase_storage,
    upload_knowledge_doc_to_supabase_storage,
)

logger = logging.getLogger("opsmind.api.knowledge")
_chunk_text = chunk_text

MAX_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
SUPPORTED_UPLOAD_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


class KnowledgeDocumentCreate(BaseModel):
    title: str = Field(min_length=2, max_length=500)
    content: str = Field(min_length=10, max_length=100_000)
    source_url: str | None = None
    department_id: uuid.UUID | None = None
    scope: Literal["company_shared", "department_private"] = "company_shared"


class KnowledgeDocumentOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    department_id: uuid.UUID | None = None
    scope: str = "company_shared"
    title: str
    source: str
    status: str
    source_url: str | None = None
    mime_type: str | None = None
    storage_path: str | None = None
    size_bytes: int | None = None
    chunk_count: int = 0
    preview: str = ""
    indexed_at: datetime | None = None
    created_at: datetime


def extract_text_from_document_bytes(filename: str, raw_bytes: bytes) -> tuple[str, str]:
    """Extract clean text and canonical MIME type from a `.pdf`, `.docx`, `.txt`, or `.md` binary."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_UPLOAD_EXTENSIONS.keys()))
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unsupported file format '{ext or 'unknown'}'. Allowed formats: {allowed}.",
        )
    if not raw_bytes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"File exceeds the 10 MB limit ({len(raw_bytes)} bytes).",
        )

    canonical_mime = SUPPORTED_UPLOAD_EXTENSIONS[ext]
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            extracted = "\n\n".join(p for p in pages if p)
        elif ext == ".docx":
            from docx import Document as DocxDocument

            docx_obj = DocxDocument(io.BytesIO(raw_bytes))
            paras = [p.text.strip() for p in docx_obj.paragraphs if p.text and p.text.strip()]
            for table in docx_obj.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                    if cells:
                        paras.append(" | ".join(cells))
            extracted = "\n\n".join(paras)
        else:
            extracted = raw_bytes.decode("utf-8", errors="replace")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Could not extract text from '{Path(filename).name}': {type(exc).__name__}.",
        ) from exc

    cleaned = extracted.replace("\x00", "").strip()
    if len(cleaned) < 10:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Extracted document text must contain at least 10 readable characters.",
        )
    return cleaned, canonical_mime


def _persist_knowledge_document(
    tc: TenantContext,
    *,
    clean_title: str,
    clean_content: str,
    scope: Literal["company_shared", "department_private"],
    department_id: uuid.UUID | None,
    source_url: str | None,
    mime_type: str,
    raw_bytes: bytes,
    upload_filename: str | None,
) -> KnowledgeDocumentOut:
    """Validate scope/RBAC, optionally persist binary to Supabase Storage (`knowledge-docs`), chunk, and embed."""
    if scope == "department_private" and department_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "department_id is required when scope is department_private.",
        )
    from app.services import department as department_service

    if scope == "company_shared" and not department_service.is_company_admin(tc.role):
        # F2-09: company-shared documents feed every department's RAG; only owners/admins publish them.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only company owners and admins can publish company-shared documents.",
        )
    if department_id is not None:
        department_service.check_department_access(
            tc.db,
            tenant_id=tc.tenant_id,
            user_id=tc.user.id,
            role=tc.role,
            department_id=department_id,
            require_write=True,
        )

    now = datetime.now(UTC)
    doc_id = uuid.uuid4()
    content_hash = hashlib.sha256(raw_bytes).hexdigest()

    storage_path: str | None = None
    try:
        storage_path = upload_knowledge_doc_to_supabase_storage(
            tenant_id=tc.tenant_id,
            department_id=department_id,
            document_id=doc_id,
            content_hash=content_hash,
            filename=upload_filename or f"{clean_title[:60]}.txt",
            mime_type=mime_type,
            data=raw_bytes,
        )
    except StorageUploadError as exc:
        if upload_filename is not None:
            
            msg = str(exc)
            if "not configured" not in msg.lower():
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY,
                    f"Could not save document to Supabase Storage bucket 'knowledge-docs': {msg}",
                ) from exc
            logger.info("Supabase Storage not configured; indexing uploaded file chunks without remote binary.")

    # F3-09: the binary is already in Storage; if indexing/DB work fails, remove it so it
    # doesn't become an orphaned blob.
    try:
        doc = Document(
            id=doc_id,
            tenant_id=tc.tenant_id,
            department_id=department_id,
            scope=scope,
            source=DocumentSource.UPLOAD,
            title=clean_title,
            source_url=source_url.strip() if source_url else None,
            mime_type=mime_type,
            size_bytes=len(raw_bytes),
            storage_path=storage_path,
            content_hash=content_hash,
            status=DocumentStatus.READY,
            indexed_at=now,
            uploaded_by=tc.user.id,
        )
        tc.db.add(doc)
        tc.db.flush()

        chunks = chunk_text(clean_content)
        vectors, emb_model = embed_document_chunks(chunks, title=clean_title)
        for idx, chunk_str in enumerate(chunks):
            vec = vectors[idx] if idx < len(vectors) else None
            tc.db.add(
                DocChunk(
                    tenant_id=tc.tenant_id,
                    document_id=doc.id,
                    chunk_index=idx,
                    content=chunk_str,
                    token_count=max(1, len(chunk_str.split())),
                    metadata_={
                        "title": clean_title,
                        "scope": scope,
                        "storage_path": storage_path,
                        "filename": upload_filename,
                    },
                    embedding=vec,
                    embedding_model=emb_model if vec is not None else None,
                )
            )

        tc.db.add(
            AuditLog(
                tenant_id=tc.tenant_id,
                actor_user_id=tc.user.id,
                action="document.created",
                entity_type="document",
                entity_id=str(doc.id),
                details={
                    "title": clean_title,
                    "chunks": len(chunks),
                    "scope": scope,
                    "mime_type": mime_type,
                    "storage_path": storage_path,
                },
            )
        )
        tc.db.flush()
    except Exception:
        if storage_path:
            try:
                delete_knowledge_doc_from_supabase_storage(storage_path=storage_path)
            except Exception:  # noqa: BLE001
                logger.warning("Could not remove orphaned storage object %s", storage_path)
        raise

    return KnowledgeDocumentOut(
        id=doc.id,
        tenant_id=doc.tenant_id,
        department_id=doc.department_id,
        scope=doc.scope,
        title=doc.title,
        source=doc.source.value,
        status=doc.status.value,
        source_url=doc.source_url,
        mime_type=doc.mime_type,
        storage_path=doc.storage_path,
        size_bytes=doc.size_bytes,
        chunk_count=len(chunks),
        preview=chunks[0][:240] if chunks else "",
        indexed_at=doc.indexed_at,
        created_at=doc.created_at,
    )


@router.get("", response_model=list[KnowledgeDocumentOut])
def list_knowledge_documents(
    tc: Annotated[TenantContext, Depends(require_permission(Permission.KNOWLEDGE_READ))],
    department_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[KnowledgeDocumentOut]:
    from app.services import department as department_service

    stmt = select(Document).where(Document.tenant_id == tc.tenant_id)
    if department_id is not None:
        department_service.check_department_access(
            tc.db,
            tenant_id=tc.tenant_id,
            user_id=tc.user.id,
            role=tc.role,
            department_id=department_id,
            require_write=False,
        )
        stmt = stmt.where(
            or_(Document.department_id == department_id, Document.scope == "company_shared")
        )
    elif not department_service.is_company_admin(tc.role):
        assigned_ids = department_service.get_assigned_department_ids(
            tc.db, tc.tenant_id, tc.user.id
        ) 
        if assigned_ids:
            stmt = stmt.where(
                or_(
                    Document.scope == "company_shared",
                    Document.department_id.in_(assigned_ids),
                )
            )
        else:
            stmt = stmt.where(Document.scope == "company_shared")
    docs = tc.db.scalars(stmt.order_by(Document.created_at.desc())).all()

    results: list[KnowledgeDocumentOut] = []
    for doc in docs:
        chunk_count = tc.db.scalar(
            select(func.count(DocChunk.id)).where(
                DocChunk.tenant_id == tc.tenant_id,
                DocChunk.document_id == doc.id,
            )
        ) or 0
        first_chunk = tc.db.scalar(
            select(DocChunk.content)
            .where(DocChunk.tenant_id == tc.tenant_id, DocChunk.document_id == doc.id)
            .order_by(DocChunk.chunk_index.asc())
            .limit(1)
        )
        results.append(
            KnowledgeDocumentOut(
                id=doc.id,
                tenant_id=doc.tenant_id,
                department_id=doc.department_id,
                scope=doc.scope,
                title=doc.title,
                source=doc.source.value,
                status=doc.status.value,
                source_url=doc.source_url,
                mime_type=doc.mime_type,
                storage_path=doc.storage_path,
                size_bytes=doc.size_bytes,
                chunk_count=int(chunk_count),
                preview=(first_chunk or "")[:240],
                indexed_at=doc.indexed_at,
                created_at=doc.created_at,
            )
        )
    return results


@router.post("", response_model=KnowledgeDocumentOut, status_code=status.HTTP_201_CREATED)
def create_knowledge_document(
    payload: KnowledgeDocumentCreate,
    tc: Annotated[TenantContext, Depends(require_permission(Permission.KNOWLEDGE_WRITE))],
) -> KnowledgeDocumentOut:
    clean_title = payload.title.strip()
    clean_content = payload.content.strip()
    encoded = clean_content.encode("utf-8")
    return _persist_knowledge_document(
        tc,
        clean_title=clean_title,
        clean_content=clean_content,
        scope=payload.scope,
        department_id=payload.department_id,
        source_url=payload.source_url,
        mime_type="text/plain",
        raw_bytes=encoded,
        upload_filename=None,
    )


@router.post("/upload", response_model=KnowledgeDocumentOut, status_code=status.HTTP_201_CREATED)
def upload_knowledge_document_file(
    tc: Annotated[TenantContext, Depends(require_permission(Permission.KNOWLEDGE_WRITE))],
    file: Annotated[UploadFile, File(...)],
    title: Annotated[str | None, Form()] = None,
    scope: Annotated[Literal["company_shared", "department_private"], Form()] = "company_shared",
    department_id: Annotated[str | None, Form()] = None,
    source_url: Annotated[str | None, Form()] = None,
) -> KnowledgeDocumentOut:
    """Upload a `.pdf`, `.docx`, `.txt`, or `.md` file to the Supabase Storage `knowledge-docs` bucket,
    extract its text, and index chunked + 384-d embedded `doc_chunks` rows."""
    filename = (file.filename or "document.txt").strip()
    # F3-02: plain `def` runs in the threadpool, so parsing/embedding never blocks the event loop.
    # F3-11: read at most limit+1 bytes instead of the whole (possibly huge) upload into memory.
    raw_bytes = file.file.read(MAX_UPLOAD_SIZE_BYTES + 1)
    extracted_text, canonical_mime = extract_text_from_document_bytes(filename, raw_bytes)

    default_title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or "Uploaded Document"
    clean_title = (title or "").strip() or default_title
    if len(clean_title) < 2:
        clean_title = f"{clean_title} Document"
    clean_title = clean_title[:500]

    parsed_dept_id: uuid.UUID | None = None
    if department_id and department_id.strip():
        try:
            parsed_dept_id = uuid.UUID(department_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "department_id must be a valid UUID.",
            ) from exc

    return _persist_knowledge_document(
        tc,
        clean_title=clean_title,
        clean_content=extracted_text,
        scope=scope,
        department_id=parsed_dept_id,
        source_url=source_url,
        mime_type=canonical_mime,
        raw_bytes=raw_bytes,
        upload_filename=filename,
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_knowledge_document(
    document_id: uuid.UUID,
    tc: Annotated[TenantContext, Depends(require_permission(Permission.KNOWLEDGE_WRITE))],
) -> None:
    from app.services import department as department_service

    doc = tc.db.scalar(
        select(Document).where(Document.tenant_id == tc.tenant_id, Document.id == document_id)
    )
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Knowledge document not found")

    if doc.scope == "company_shared" or doc.department_id is None:
        if not department_service.is_company_admin(tc.role):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Only company owners or admins can delete company_shared documents.",
            )
    else:
        department_service.check_department_access(
            tc.db,
            tenant_id=tc.tenant_id,
            user_id=tc.user.id,
            role=tc.role,
            department_id=doc.department_id,
            require_write=True,
        )

    title = doc.title
    old_storage_path = doc.storage_path
    tc.db.delete(doc)
    tc.db.add(
        AuditLog(
            tenant_id=tc.tenant_id,
            actor_user_id=tc.user.id,
            action="document.deleted",
            entity_type="document",
            entity_id=str(document_id),
            details={"title": title, "storage_path": old_storage_path},
        )
    )
    tc.db.flush()
    if old_storage_path:
        delete_knowledge_doc_from_supabase_storage(storage_path=old_storage_path)


@router.post("/sync/{connection_id}")
def sync_connection_knowledge(
    connection_id: uuid.UUID,
    tc: Annotated[TenantContext, Depends(require_permission(Permission.KNOWLEDGE_WRITE))],
) -> dict[str, Any]:
    from app.services import department as department_service
    from app.services.knowledge_sync import sync_connector_to_knowledge_hub

    conn = tc.db.scalar(
        select(Connection).where(Connection.tenant_id == tc.tenant_id, Connection.id == connection_id)
    )
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")
    if conn.department_id is not None:
        department_service.check_department_access(
            tc.db,
            tenant_id=tc.tenant_id,
            user_id=tc.user.id,
            role=tc.role,
            department_id=conn.department_id,
            require_write=True,
        )
    return sync_connector_to_knowledge_hub(
        tc.db,
        tenant_id=tc.tenant_id,
        connection_id=connection_id,
        actor_user_id=tc.user.id,
    )
