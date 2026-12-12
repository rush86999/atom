"""
Business Facts Admin Routes

REST API for managing business facts with JIT citations.
Supports document upload, fact extraction, and CRUD operations.
"""

import asyncio
from datetime import datetime
import logging
import os
import re
import tempfile
from typing import Any, Dict, List, Optional
import uuid
from fastapi import Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from core.agent_world_model import BusinessFact, WorldModelService
from core.auth import get_current_user
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.models import UserRole
from core.policy_fact_extractor import get_policy_fact_extractor, ExtractionResult
from core.security.rbac import require_role


def _sanitize_filename(filename: Optional[str]) -> str:
    """Strip path components and dangerous characters from a user-supplied filename.

    SECURITY: defends against path traversal via '../../etc/passwd' style
    filenames. Returns a basename-only, alphanumeric-plus-dash string.
    """
    if not filename:
        return "upload"
    # Take basename only — strips any directory components
    base = os.path.basename(filename)
    # Replace any character that isn't alphanumeric, dot, dash, or underscore
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    # Limit length
    return safe[:128] if safe else "upload"

logger = logging.getLogger(__name__)


def _fact_revision(fact: Any) -> Optional[str]:
    """Return a fact's revision when it is a string, else None."""
    revision = getattr(fact, "revision", None)
    return revision if isinstance(revision, str) else None


# 2026-10-27 whole-app pass: these are workspace-scoped governance
# surfaces. The sidebar exposes them at workspace_admin+ and a
# workspace_admin is the admin a workspace actually has; gate at
# WORKSPACE_ADMIN, not the platform ADMIN tier.
router = BaseAPIRouter(prefix="/api/admin/governance/facts", tags=["Business Facts"])


class FactResponse(BaseModel):
    id: str
    fact: str
    citations: List[str]
    reason: str
    domain: str
    verification_status: str
    created_at: datetime
    revision: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class FactHistoryEntry(BaseModel):
    action: str
    actor: str
    revision: str
    fact: str
    reason: str
    domain: str
    verification_status: str
    citations: List[str]


class FactCreateRequest(BaseModel):
    fact: str
    citations: List[str] = []
    reason: str = ""
    domain: str = "general"


class FactUpdateRequest(BaseModel):
    fact: Optional[str] = None
    citations: Optional[List[str]] = None
    reason: Optional[str] = None
    domain: Optional[str] = None
    verification_status: Optional[str] = None
    expected_revision: Optional[str] = None


class ExtractionResponse(BaseModel):
    success: bool
    facts_extracted: int
    facts: List[FactResponse]
    source_document: str
    extraction_time: float


@router.get("", response_model=List[FactResponse])
async def list_facts(
    status: Optional[str] = None,
    domain: Optional[str] = None,
    limit: int = 100,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN)),
):
    """
    List all business facts with optional filters.
    """
    # Get workspace from user context
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    
    wm = WorldModelService(workspace_id)
    facts = await wm.list_all_facts(status=status, domain=domain, limit=limit)
    
    return [
        FactResponse(
            id=f.id,
            fact=f.fact,
            citations=f.citations,
            reason=f.reason,
            domain=(f.metadata or {}).get("domain") or "general",
            verification_status=f.verification_status,
            created_at=f.created_at,
            revision=_fact_revision(f)
        )
        for f in facts
        if status == "deleted" or f.verification_status != "deleted"
    ]


@router.get("/{fact_id}", response_model=FactResponse)
async def get_fact(
    fact_id: str,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN)),
):
    """
    Get a specific fact by ID.
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    wm = WorldModelService(workspace_id)
    
    fact = await wm.get_fact_by_id(fact_id)
    if not fact:
        raise router.not_found_error("Business fact", fact_id)
    
    return FactResponse(
        id=fact.id,
        fact=fact.fact,
        citations=fact.citations,
        reason=fact.reason,
        domain=(fact.metadata or {}).get("domain") or "general",
        verification_status=fact.verification_status,
        created_at=fact.created_at,
        revision=_fact_revision(fact)
    )


@router.get("/{fact_id}/history", response_model=List[FactHistoryEntry])
async def get_fact_history(
    fact_id: str,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN)),
):
    """
    Get the revision history of a specific fact (newest first).
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    wm = WorldModelService(workspace_id)

    try:
        history = await asyncio.to_thread(
            wm.db.list_fact_history, fact_id
        )
    except Exception as e:
        logger.error(f"Failed to list fact history for {fact_id}: {e}")
        raise HTTPException(
            status_code=503, detail="Fact history storage unavailable"
        )

    if history is None:
        raise router.not_found_error("Business fact", fact_id)

    try:
        return [
            FactHistoryEntry(
                action=str(item.get("action") or ""),
                actor=str(item.get("actor") or ""),
                revision=str(item.get("revision") or ""),
                fact=str(item.get("fact") or ""),
                reason=str(item.get("reason") or ""),
                domain=str(item.get("domain") or "general"),
                verification_status=str(
                    item.get("verification_status") or ""
                ),
                citations=[
                    str(citation)
                    for citation in (item.get("citations") or [])
                ],
            )
            for item in reversed(history)
        ]
    except Exception as e:
        logger.error(f"Failed to build fact history for {fact_id}: {e}")
        raise HTTPException(
            status_code=503, detail="Fact history storage unavailable"
        )


@router.post("", response_model=FactResponse, status_code=201)
async def create_fact(
    request: FactCreateRequest,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN))
):
    """
    Manually create a new business fact.
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    wm = WorldModelService(workspace_id)
    
    fact = BusinessFact(
        id=str(uuid.uuid4()),
        fact=request.fact,
        citations=request.citations,
        reason=request.reason,
        source_agent_id=f"user:{current_user.id}",
        created_at=datetime.now(),
        last_verified=datetime.now(),
        verification_status="verified",
        metadata={"domain": request.domain or "general"}
    )
    
    success = await wm.record_business_fact(
        fact, actor_id=str(current_user.id)
    )
    if not success:
        raise router.internal_error(message="Failed to create fact")
    
    return FactResponse(
        id=fact.id,
        fact=fact.fact,
        citations=fact.citations,
        reason=fact.reason,
        domain=request.domain or "general",
        verification_status=fact.verification_status,
        created_at=fact.created_at,
        revision=_fact_revision(fact)
    )


@router.put("/{fact_id}", response_model=FactResponse)
async def update_fact(
    fact_id: str,
    request: FactUpdateRequest,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN))
):
    """
    Update an existing fact.
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    wm = WorldModelService(workspace_id)
    
    existing = await wm.get_fact_by_id(fact_id)
    if not existing:
        raise router.not_found_error("Business fact", fact_id)

    existing_revision = _fact_revision(existing)
    if existing.verification_status == "deleted":
        raise router.conflict_error(
            "This fact changed. Review the latest version before saving."
        )
    if (
        request.expected_revision is not None
        and request.expected_revision != existing_revision
    ):
        raise router.conflict_error(
            "This fact changed. Review the latest version before saving."
        )

    from datetime import datetime, timezone

    has_updates = any(
        value is not None
        for value in (
            request.fact,
            request.citations,
            request.reason,
            request.domain,
            request.verification_status,
        )
    )
    if not has_updates:
        return FactResponse(
            id=existing.id,
            fact=existing.fact,
            citations=existing.citations,
            reason=existing.reason,
            domain=(existing.metadata or {}).get("domain") or "general",
            verification_status=existing.verification_status,
            created_at=existing.created_at,
            revision=_fact_revision(existing),
        )

    existing_metadata = dict(existing.metadata or {})
    domain = (
        request.domain
        if request.domain is not None
        else existing_metadata.get("domain")
    ) or "general"

    # Preserve metadata (e.g. sensitivity) while preventing canonical field
    # names from overriding the explicit BusinessFact fields below.
    canonical_keys = {
        "id",
        "fact",
        "citations",
        "reason",
        "source_agent_id",
        "created_at",
        "last_verified",
        "verification_status",
        "domain",
    }
    metadata = {
        key: value
        for key, value in existing_metadata.items()
        if key not in canonical_keys
    }
    metadata["domain"] = domain

    updated_fact = BusinessFact(
        id=existing.id,
        fact=request.fact if request.fact is not None else existing.fact,
        citations=(
            request.citations
            if request.citations is not None
            else existing.citations
        ),
        reason=request.reason if request.reason is not None else existing.reason,
        source_agent_id=existing.source_agent_id,
        created_at=existing.created_at,
        last_verified=datetime.now(timezone.utc),
        verification_status=(
            request.verification_status
            if request.verification_status is not None
            else existing.verification_status
        ),
        metadata=metadata,
        revision=existing_revision,
    )

    if not await wm.record_business_fact(
        updated_fact,
        replace_existing=True,
        actor_id=str(current_user.id),
    ):
        latest = await wm.get_fact_by_id(fact_id)
        if latest is None or _fact_revision(latest) != existing_revision:
            raise router.conflict_error(
                "This fact changed. Review the latest version before saving."
            )
        raise router.internal_error("Failed to update business fact")

    return FactResponse(
        id=updated_fact.id,
        fact=updated_fact.fact,
        citations=updated_fact.citations,
        reason=updated_fact.reason,
        domain=(updated_fact.metadata or {}).get("domain") or "general",
        verification_status=updated_fact.verification_status,
        created_at=updated_fact.created_at,
        revision=_fact_revision(updated_fact),
    )


@router.delete("/{fact_id}")
async def delete_fact(
    fact_id: str,
    expected_revision: Optional[str] = None,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN))
):
    """
    Soft delete a fact.
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    wm = WorldModelService(workspace_id)
    
    if expected_revision is not None:
        success = await wm.delete_fact(
            fact_id,
            expected_revision=expected_revision,
            actor_id=str(current_user.id),
        )
    else:
        success = await wm.delete_fact(
            fact_id, actor_id=str(current_user.id)
        )
    if success:
        return {"status": "deleted", "id": fact_id}

    current = await wm.get_fact_by_id(fact_id)
    if current is None:
        raise router.not_found_error("Business fact", fact_id)

    if expected_revision is not None and (
        _fact_revision(current) != expected_revision
        or current.verification_status == "deleted"
    ):
        raise router.conflict_error("This fact changed. Review the latest version before deleting it.")

    raise router.internal_error("Failed to save fact deletion")


@router.post("/upload", response_model=ExtractionResponse)
async def upload_and_extract(
    file: UploadFile = File(...),
    domain: str = Form(default="general"),
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN))
):
    """
    Upload a policy document to R2 and extract business facts.
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"

    # SECURITY: sanitize filename to prevent path traversal
    safe_filename = _sanitize_filename(file.filename)

    # SECURITY: enforce upload size cap BEFORE reading into memory (OOM DoS
    # protection, mirrors document_ingestion R21 pattern). MAX_UPLOAD_BYTES is
    # in bytes; default 50 MiB.
    MAX_FILE_SIZE = int(os.getenv("MAX_UPLOAD_BYTES", "52428800"))
    if file.size is not None and file.size > MAX_FILE_SIZE:
        raise router.validation_error(
            field="file",
            message=f"File exceeds maximum size of {MAX_FILE_SIZE // (1024 * 1024)} MiB",
        )

    # Validate file type
    allowed_extensions = ['.pdf', '.docx', '.doc', '.txt', '.png', '.tiff', '.tif', '.jpeg', '.jpg']
    ext = os.path.splitext(safe_filename)[1].lower()
    if ext not in allowed_extensions:
        raise router.validation_error(
            field="file",
            message=f"Unsupported file type: {ext}. Allowed: {', '.join(allowed_extensions)}"
        )

    # Save to temp file for extraction
    temp_dir = tempfile.mkdtemp()
    temp_path = os.path.join(temp_dir, safe_filename)

    try:
        content = await file.read()
        if len(content) > MAX_FILE_SIZE:
            raise router.validation_error(
                field="file",
                message=f"File exceeds maximum size of {MAX_FILE_SIZE // (1024 * 1024)} MiB",
            )
        with open(temp_path, 'wb') as f:
            f.write(content)

        # 1. Upload to R2 (Persistent Storage)
        from core.storage import get_storage_service
        storage = get_storage_service()
        file_key = f"business_facts/{workspace_id}/{uuid.uuid4()}/{safe_filename}"
        
        # Reset file pointer for upload if needed, or just upload bytes
        # Since we have 'content' in memory, we can wrap it
        import io
        s3_uri = storage.upload_file(io.BytesIO(content), file_key, content_type=file.content_type)
        
        # 2. Extract facts using local temp file
        extractor = get_policy_fact_extractor(workspace_id)
        result: ExtractionResult = await extractor.extract_facts_from_document(
            document_path=temp_path,
            user_id=str(current_user.id)
        )
        
        # 3. Store Facts with R2 Citation
        wm = WorldModelService(workspace_id)
        business_facts = []
        
        for extracted in result.facts:
            # Citation format: s3://bucket/key
            citation = s3_uri  
            
            fact = BusinessFact(
                id=str(uuid.uuid4()),
                fact=extracted.fact,
                citations=[citation],
                reason=f"Extracted from {file.filename}",
                source_agent_id=f"user:{current_user.id}",
                created_at=datetime.now(),
                last_verified=datetime.now(),
                verification_status="verified", # Initial upload is considered valid
                metadata={"domain": extracted.domain or domain or "general"}
            )
            business_facts.append(fact)
        
        # Bulk store
        stored_count = await wm.bulk_record_facts(business_facts)
        
        logger.info(f"Extracted and stored {stored_count} facts from {file.filename} (Archived to {s3_uri})")
        
        return ExtractionResponse(
            success=True,
            facts_extracted=stored_count,
            facts=[
                FactResponse(
                    id=f.id,
                    fact=f.fact,
                    citations=f.citations,
                    reason=f.reason,
                    domain=(f.metadata or {}).get("domain") or "general",
                    verification_status=f.verification_status,
                    created_at=f.created_at,
                    revision=_fact_revision(f)
                )
                for f in business_facts
            ],
            source_document=safe_filename,
            extraction_time=result.extraction_time
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to extract facts from {file.filename}: {e}")
        raise router.internal_error(message="Failed to extract facts", details={"error": "Internal error"})
    
    finally:
        # Cleanup temp file
        try:
            os.unlink(temp_path)
            os.rmdir(temp_dir)
        except Exception as e:
            pass


@router.post("/{fact_id}/verify-citation")
async def verify_citation(
    fact_id: str,
    current_user = Depends(get_current_user),
    _ = Depends(require_role(UserRole.WORKSPACE_ADMIN))
):
    """
    Re-verify that a fact's citation sources still exist in R2/S3.
    """
    workspace_id = getattr(current_user, 'workspace_id', None) or "default"
    wm = WorldModelService(workspace_id)
    
    fact = await wm.get_fact_by_id(fact_id)
    if not fact:
        raise router.not_found_error("Business fact", fact_id)
    
    from core.storage import get_storage_service
    storage = get_storage_service()
    
    verification_results = []
    all_valid = True
    
    for citation in fact.citations:
        exists = False
        
        # Check S3/R2
        if citation.startswith("s3://"):
            try:
                # s3://bucket/key -> extract key
                # We assume bucket matches, or we parse it. 
                # Our storage service uses env bucket.
                bucket_name = storage.bucket
                if f"s3://{bucket_name}/" in citation:
                    key = citation.replace(f"s3://{bucket_name}/", "")
                    exists = storage.check_exists(key)
                else:
                    # Cross-bucket or legacy? Assume false or try generic check if we supported it
                    # Just generic parse for robustness
                    parts = citation.replace("s3://", "").split("/", 1)
                    if len(parts) == 2 and parts[0] == bucket_name:
                        exists = storage.check_exists(parts[1])
            except Exception as e:
                logger.warning(f"Failed to check S3 citation {citation}: {e}")
        
        # Fallback: Check Local (Legacy)
        else:
            filename = citation.split(":")[0]
            for base_path in ["/app/uploads", "/tmp", os.getcwd()]:
                full_path = os.path.join(base_path, filename)
                if os.path.exists(full_path):
                    exists = True
                    break
        
        verification_results.append({
            "citation": citation,
            "exists": exists,
            "source": "R2" if citation.startswith("s3://") else "Local"
        })
        
        if not exists:
            all_valid = False
            logger.warning(f"Verification failed for citation: {citation}")
    
    # Update verification status
    new_status = "verified" if all_valid else "outdated"
    revision = _fact_revision(fact)
    if revision is not None:
        updated = await wm.update_fact_verification(
            fact_id,
            new_status,
            expected_revision=revision,
            actor_id=str(current_user.id),
        )
    else:
        updated = await wm.update_fact_verification(
            fact_id, new_status, actor_id=str(current_user.id)
        )
    if updated is False:
        raise router.internal_error("Failed to update fact verification")
    
    return {
        "fact_id": fact_id,
        "new_status": new_status,
        "citations": verification_results
    }
