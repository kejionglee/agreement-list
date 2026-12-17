"""FastAPI application and API routes."""
import csv
import io
import json
import logging
import os
import re
import threading
from contextlib import contextmanager
import time
from collections import OrderedDict, deque
from datetime import date
from numbers import Number
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Query, Request, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only
from pydantic import ValidationError

from app.database import SessionLocal, engine, get_db
from app import models, schemas, crud
from app import document_templates, template_editor, template_ingestion
from app.duration import resolve_tenant_duration
from app.payments import calculate_outstanding
from app.party_identity import visible_identity_value
from app.migrate import run_migrations
from app.auth import (
    hash_password, verify_password_constant_cost, create_access_token,
    get_current_user,
)

app = FastAPI(title="Tenancy & Sale Dashboard API", version="1.0.0")
logger = logging.getLogger("uvicorn.error")
_AGREEMENT_COLUMNS = set(models.Agreement.__table__.columns.keys())
_AGREEMENT_FILTER_COLUMNS = _AGREEMENT_COLUMNS | {"landlord_display", "tenant_display"}
_PREFERENCE_COLUMNS = _AGREEMENT_COLUMNS | {"_status"}
MAX_STORED_TEMPLATE_COUNT = 250
MAX_STORED_TEMPLATE_BYTES = 250 * 1024 * 1024
_TEMPLATE_LIBRARY_ADVISORY_LOCK_ID = 0x41475245454D454E
_TEMPLATE_LIBRARY_WRITE_LOCK = threading.RLock()
_LOGIN_RATE_WINDOW_SECONDS = 60.0
_LOGIN_RATE_IP_LIMIT = 30
_LOGIN_RATE_EMAIL_LIMIT = 10
_LOGIN_RATE_MAX_BUCKETS = 10_000
_login_rate_lock = threading.Lock()
_login_rate_buckets: OrderedDict[str, deque[float]] = OrderedDict()


def _safe_file_name(value: str, fallback: str = "document") -> str:
    """Return an ASCII, path-free filename suitable for response headers."""
    leaf = value.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(char for char in leaf if char.isascii() and (char.isalnum() or char in "-_. "))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")[:180]
    return cleaned or fallback


def _consume_login_attempt(request: Request, email: str) -> Optional[int]:
    """Record an attempt and return Retry-After seconds when locally limited."""
    client_host = request.client.host if request.client else "unknown"
    keys_and_limits = (
        (f"ip:{client_host}", _LOGIN_RATE_IP_LIMIT),
        (f"email:{email}", _LOGIN_RATE_EMAIL_LIMIT),
    )
    now = time.monotonic()
    cutoff = now - _LOGIN_RATE_WINDOW_SECONDS
    with _login_rate_lock:
        prepared: list[tuple[str, deque[float]]] = []
        retry_after = 0
        for key, limit in keys_and_limits:
            attempts = _login_rate_buckets.get(key, deque())
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= limit:
                retry_after = max(
                    retry_after,
                    max(1, int(_LOGIN_RATE_WINDOW_SECONDS - (now - attempts[0]) + 0.999)),
                )
            prepared.append((key, attempts))
        if retry_after:
            return retry_after
        for key, attempts in prepared:
            attempts.append(now)
            _login_rate_buckets[key] = attempts
            _login_rate_buckets.move_to_end(key)
        while len(_login_rate_buckets) > _LOGIN_RATE_MAX_BUCKETS:
            _login_rate_buckets.popitem(last=False)
    return None


def _safe_docx_name(value: str, fallback: str = "document.docx") -> str:
    """Return an ASCII, header-safe DOCX filename."""
    cleaned = _safe_file_name(value, fallback)
    if not cleaned.lower().endswith(".docx"):
        cleaned += ".docx"
    return cleaned


def _default_template_category(name: str) -> str:
    lowered = name.casefold()
    if re.search(r"\btnb\b", lowered):
        return "TNB"
    if re.search(r"\bpba\b", lowered):
        return "PBA"
    if "tenancy agreement" in lowered:
        return "Tenancy"
    return "Authorisation"


def _normalize_template_category(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned:
        return None
    if len(cleaned) > 60:
        raise HTTPException(status_code=422, detail="Template category must be 60 characters or fewer")
    return cleaned


def _template_payload(template: models.DocumentTemplate) -> dict:
    placeholders = document_templates.placeholders_from_json(template.placeholders_json)
    file_kind = getattr(template, "file_kind", None) or "docx"
    stored_category = getattr(template, "category", None)
    return {
        "id": template.id,
        "name": template.name,
        "category": stored_category or _default_template_category(template.name),
        "file_name": template.file_name,
        "file_kind": file_kind,
        "file_size": template.file_size,
        "placeholders": placeholders,
        "custom_placeholders": document_templates.custom_placeholders(placeholders),
        "generatable": file_kind == "docx" and bool(placeholders),
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }


def _ensure_template_capacity(
    db: Session,
    *,
    incoming_count: int,
    incoming_bytes: int,
) -> None:
    """Keep the shared template library within bounded database storage."""
    stored_count, stored_bytes = db.query(
        func.count(models.DocumentTemplate.id),
        func.coalesce(func.sum(models.DocumentTemplate.file_size), 0),
    ).one()
    if int(stored_count or 0) + incoming_count > MAX_STORED_TEMPLATE_COUNT:
        raise HTTPException(
            status_code=409,
            detail=f"The template library is limited to {MAX_STORED_TEMPLATE_COUNT} files. Delete an unused format and try again.",
        )
    if int(stored_bytes or 0) + incoming_bytes > MAX_STORED_TEMPLATE_BYTES:
        raise HTTPException(
            status_code=409,
            detail="The template library has reached its 250 MB storage limit. Delete unused formats and try again.",
        )


@contextmanager
def _template_library_write_guard(db: Session):
    """Serialize quota checks with writes locally and across PostgreSQL workers."""
    with _TEMPLATE_LIBRARY_WRITE_LOCK:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"),
                {"lock_id": _TEMPLATE_LIBRARY_ADVISORY_LOCK_ID},
            )
        yield


def _validate_stored_template(template: models.DocumentTemplate) -> bytes:
    """Revalidate legacy database blobs before they leave the service."""
    kind = (getattr(template, "file_kind", None) or "docx").casefold()
    try:
        if kind == "docx":
            # Legacy rows may predate native-field masking or AlternateContent sync.
            masked = document_templates.mask_native_merge_fields(template.file_data)
            synced, _ = template_editor.sync_alternate_content(masked)
            return synced
        elif kind == "pdf":
            document_templates.validate_pdf(template.file_data)
        else:
            raise document_templates.TemplateValidationError("This stored template type is not supported.")
    except document_templates.TemplateValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"This stored template did not pass the current safety checks: {exc}",
        ) from exc
    raise HTTPException(status_code=422, detail="This stored template type is not supported.")


def _parse_col_filters(request: Request) -> Optional[dict]:
    """Extract validated ``cf_`` filters, accepting lossless JSON arrays.

    A JSON array preserves values containing the legacy ``||`` delimiter and
    meaningful leading/trailing whitespace. Plain strings remain supported for
    older clients and are interpreted by the CRUD compatibility path.
    """
    out = {}
    for key, val in request.query_params.items():
        if not key.startswith("cf_") or not val.strip():
            continue
        column = key[3:]
        if column not in _AGREEMENT_FILTER_COLUMNS:
            raise HTTPException(status_code=400, detail=f"Invalid filter column: {column}")
        if len(val) > 10_000:
            raise HTTPException(status_code=400, detail=f"Filter is too large: {column}")
        try:
            decoded = json.loads(val)
        except (json.JSONDecodeError, TypeError):
            decoded = None
        if isinstance(decoded, list):
            if any(not isinstance(value, str) for value in decoded):
                raise HTTPException(
                    status_code=400,
                    detail=f"Filter values must be strings: {column}",
                )
            if decoded:
                out[column] = decoded
        else:
            out[column] = val
    return out or None


def _load_json(raw: Optional[str]):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def _clean_column_list(values: Optional[list[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    if len(values) > len(_PREFERENCE_COLUMNS):
        raise HTTPException(status_code=422, detail="Too many columns")
    cleaned: list[str] = []
    for value in values:
        if value not in _PREFERENCE_COLUMNS:
            raise HTTPException(status_code=422, detail=f"Unknown column: {value}")
        if value not in cleaned:
            cleaned.append(value)
    return cleaned


def _clean_widths(values: Optional[dict]) -> Optional[dict[str, int]]:
    if values is None:
        return None
    if len(values) > len(_PREFERENCE_COLUMNS):
        raise HTTPException(status_code=422, detail="Too many column widths")
    cleaned: dict[str, int] = {}
    for column, width in values.items():
        if column not in _PREFERENCE_COLUMNS:
            raise HTTPException(status_code=422, detail=f"Unknown column: {column}")
        if not isinstance(width, (int, float)) or not 40 <= int(width) <= 800:
            raise HTTPException(status_code=422, detail=f"Invalid width for {column}")
        cleaned[column] = int(width)
    return cleaned


def _clean_room_options(values: Optional[list[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    if len(values) > 200:
        raise HTTPException(status_code=422, detail="Room options are limited to 200 items")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            raise HTTPException(status_code=422, detail="Room options must be text")
        item = re.sub(r"\s+", " ", raw).strip()
        if not item:
            continue
        if len(item) > 100:
            raise HTTPException(status_code=422, detail="Each room option must be 100 characters or fewer")
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


@app.on_event("startup")
def on_startup():
    run_migrations()


cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ── Auth ──────────────────────────────────────────────────────────────────────

@app.post("/api/auth/register", response_model=schemas.TokenResponse, status_code=201)
def register(data: schemas.UserRegister, db: Session = Depends(get_db)):
    registration_enabled = os.getenv("ALLOW_REGISTRATION", "").lower() == "true"
    if not registration_enabled:
        # Registration is never implicitly opened by an empty user table. An
        # administrator must deliberately enable the endpoint for bootstrap.
        raise HTTPException(status_code=403, detail="Account registration is disabled")
    email = str(data.email).strip().lower()
    existing = db.query(models.User).filter(models.User.email == email).first()
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")
    user = models.User(email=email, hashed_password=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered")
    db.refresh(user)
    token = create_access_token(user.id, user.email)
    return schemas.TokenResponse(access_token=token, user_id=user.id, email=user.email)


@app.post("/api/auth/login", response_model=schemas.TokenResponse)
def login(request: Request, data: schemas.UserLogin, db: Session = Depends(get_db)):
    email = str(data.email).strip().lower()
    retry_after = _consume_login_attempt(request, email)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts; please try again later",
            headers={"Retry-After": str(retry_after)},
        )
    user = db.query(models.User).filter(models.User.email == email).first()
    if not verify_password_constant_cost(
        data.password, user.hashed_password if user else None
    ):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = create_access_token(user.id, user.email)
    return schemas.TokenResponse(access_token=token, user_id=user.id, email=user.email)


@app.get("/api/auth/me", response_model=schemas.UserResponse)
def me(current_user: models.User = Depends(get_current_user)):
    return current_user


# ── User prefs (column order / visibility) ───────────────────────────────────

@app.get("/api/me/prefs")
def get_prefs(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    prefs = db.query(models.UserPrefs).filter(models.UserPrefs.user_id == current_user.id).first()
    if not prefs:
        return {"column_order": None, "visible_cols": None, "col_widths": None, "room_options": None}
    return {
        "column_order": _load_json(prefs.column_order),
        "visible_cols": _load_json(prefs.visible_cols),
        "col_widths": _load_json(prefs.col_widths),
        "room_options": _load_json(prefs.room_options),
    }


@app.put("/api/me/prefs", status_code=204)
def save_prefs(
    data: schemas.UserPrefsPayload,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    prefs = db.query(models.UserPrefs).filter(models.UserPrefs.user_id == current_user.id).first()
    if not prefs:
        prefs = models.UserPrefs(user_id=current_user.id)
        db.add(prefs)
    if data.column_order is not None:
        prefs.column_order = json.dumps(_clean_column_list(data.column_order))
    if data.visible_cols is not None:
        prefs.visible_cols = json.dumps(_clean_column_list(data.visible_cols))
    if data.col_widths is not None:
        prefs.col_widths = json.dumps(_clean_widths(data.col_widths))
    if data.room_options is not None:
        prefs.room_options = json.dumps(_clean_room_options(data.room_options))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Preferences were updated concurrently; please retry")


# ── Column Views (saved views per user) ────────────────────────────────────────

@app.get("/api/me/views")
def list_views(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.query(models.ColumnView).filter(
        models.ColumnView.user_id == current_user.id
    ).all()
    results = []
    for r in rows:
        results.append({
            "id": r.id,
            "name": r.name,
            "column_order": _load_json(r.column_order),
            "visible_cols": _load_json(r.visible_cols),
            "col_widths": _load_json(r.col_widths),
        })
    return results


@app.post("/api/me/views", status_code=201)
def create_view(
    data: schemas.ColumnViewCreate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    view = models.ColumnView(
        user_id=current_user.id,
        name=data.name,
        column_order=json.dumps(_clean_column_list(data.column_order)) if data.column_order is not None else None,
        visible_cols=json.dumps(_clean_column_list(data.visible_cols)) if data.visible_cols is not None else None,
        col_widths=json.dumps(_clean_widths(data.col_widths)) if data.col_widths is not None else None,
    )
    db.add(view)
    db.commit()
    db.refresh(view)
    return {
        "id": view.id,
        "name": view.name,
        "column_order": _load_json(view.column_order),
        "visible_cols": _load_json(view.visible_cols),
        "col_widths": _load_json(view.col_widths),
    }


@app.delete("/api/me/views/{view_id}")
def delete_view(
    view_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    view = db.query(models.ColumnView).filter(
        models.ColumnView.id == view_id,
        models.ColumnView.user_id == current_user.id,
    ).first()
    if not view:
        raise HTTPException(status_code=404, detail="View not found")
    db.delete(view)
    db.commit()
    return {"ok": True}


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Database health check failed")
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ok", "database": "ok"}


# ── Agreements (all require auth) ─────────────────────────────────────────────

@app.get("/api/parties/landlords")
def list_landlords(
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    return crud.get_distinct_landlords(db)


@app.get("/api/parties/tenants")
def list_tenants(
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    return crud.get_distinct_tenants(db)


@app.get("/api/agreements/column-values/{column}")
def get_column_values(
    column: str,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    if column not in _AGREEMENT_FILTER_COLUMNS:
        raise HTTPException(status_code=400, detail="Invalid column name")
    return crud.get_distinct_column_values(db, column)


# ── Word document templates ──────────────────────────────────────────────────

@app.get("/api/document-templates/fields")
def list_document_merge_fields(
    _: models.User = Depends(get_current_user),
):
    return document_templates.merge_field_catalog()


@app.get("/api/document-templates")
def list_document_templates(
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    # Explicitly defer the binary payload: listing metadata must not read every
    # stored DOCX/PDF blob into application memory.
    templates = db.query(models.DocumentTemplate).options(load_only(
        models.DocumentTemplate.id,
        models.DocumentTemplate.name,
        models.DocumentTemplate.category,
        models.DocumentTemplate.file_name,
        models.DocumentTemplate.file_kind,
        models.DocumentTemplate.file_size,
        models.DocumentTemplate.placeholders_json,
        models.DocumentTemplate.created_at,
        models.DocumentTemplate.updated_at,
    )).order_by(
        models.DocumentTemplate.created_at.desc(),
        models.DocumentTemplate.id.desc(),
    ).all()
    return [_template_payload(template) for template in templates]


def _audit_agreement(db: Session, agreement_id: Optional[int]):
    if agreement_id is None:
        return None
    agreement = db.get(models.Agreement, agreement_id)
    if agreement is None:
        raise HTTPException(status_code=404, detail="Agreement not found")
    return agreement


@app.get("/api/document-templates/audit")
def audit_document_templates(
    agreement_id: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    agreement = _audit_agreement(db, agreement_id)
    # Inspect one binary at a time so a library scan does not retain 250 MB.
    ids = db.query(models.DocumentTemplate.id).order_by(models.DocumentTemplate.id).all()
    results = []
    for (template_id,) in ids:
        template = db.get(models.DocumentTemplate, template_id)
        if template is None:
            continue
        result = {"id": template.id, "name": template.name, "file_name": template.file_name}
        try:
            result.update(template_editor.audit(_validate_stored_template(template), agreement, template.name))
        except (HTTPException, document_templates.TemplateValidationError) as exc:
            result.update({"status": "blocked", "error": str(exc.detail) if isinstance(exc, HTTPException) else str(exc)})
        results.append(result)
        db.expunge(template)
    return {"templates": results, "agreement_id": agreement_id}


@app.get("/api/document-templates/{template_id}/editor")
def get_template_editor(
    template_id: int,
    agreement_id: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    template = db.get(models.DocumentTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Document template not found")
    agreement = _audit_agreement(db, agreement_id)
    data = _validate_stored_template(template)
    try:
        return {
            "template": _template_payload(template),
            "revision": template_editor.revision(template.file_data, template.name, template.category or ""),
            "blocks": template_editor.read_blocks(data),
            "audit": template_editor.audit(data, agreement, template.name),
            "values": document_templates.agreement_merge_values(agreement) if agreement is not None else None,
        }
    except document_templates.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/document-templates/{template_id}/preview")
def preview_template_document(
    template_id: int,
    body: schemas.TemplatePreviewRequest,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    template = db.get(models.DocumentTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Document template not found")
    if template_editor.revision(template.file_data, template.name, template.category or "") != body.revision:
        raise HTTPException(status_code=409, detail="This template has changed. Reload the saved version before previewing or saving.")
    data = _validate_stored_template(template)
    try:
        if body.changes:
            data = template_editor.edit_blocks(data, body.changes)
        data = template_editor.preview_document(data)
        if body.use_sample and body.agreement_id is not None:
            raise HTTPException(status_code=422, detail="Choose sample data or an agreement, not both.")
        if body.use_sample or body.agreement_id is not None:
            from app.template_sample import sample_agreement
            agreement = sample_agreement(template.name) if body.use_sample else _audit_agreement(db, body.agreement_id)
            values = document_templates.agreement_merge_values(agreement)
            # Keep unresolved tags visible rather than making a blank look complete.
            fields = document_templates.extract_placeholders(data)
            values = {key: values.get(key) or "{{" + key + "}}" for key in fields}
            data = document_templates.render_docx(data, values)
    except document_templates.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return StreamingResponse(io.BytesIO(data), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@app.patch("/api/document-templates/{template_id}/editor")
def update_template_editor(
    template_id: int,
    body: schemas.TemplateTextUpdate,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    with _template_library_write_guard(db):
        template = db.query(models.DocumentTemplate).filter(models.DocumentTemplate.id == template_id).with_for_update().first()
        if template is None:
            raise HTTPException(status_code=404, detail="Document template not found")
        if template_editor.revision(template.file_data, template.name, template.category or "") != body.revision:
            raise HTTPException(status_code=409, detail="Someone changed this template. Keep your draft, reload the latest template, and apply your edits again.")
        data = _validate_stored_template(template)
        try:
            edited = template_editor.edit_blocks(data, body.changes)
            placeholders = document_templates.extract_placeholders(edited)
        except document_templates.TemplateValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        _ensure_template_capacity(db, incoming_count=0, incoming_bytes=len(edited) - template.file_size)
        template.name = body.name
        if "category" in body.model_fields_set:
            template.category = body.category
        template.file_data = edited
        template.file_size = len(edited)
        template.placeholders_json = document_templates.placeholders_to_json(placeholders)
        db.commit()
        db.refresh(template)
    return {"template": _template_payload(template), "revision": template_editor.revision(edited, template.name, template.category or ""),
            "blocks": template_editor.read_blocks(edited), "audit": template_editor.audit(edited, template_name=template.name), "values": None}


@app.post("/api/document-templates", status_code=201)
async def upload_document_template(
    name: str = Form(...),
    category: str = Form(""),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    display_name = re.sub(r"\s+", " ", name).strip()
    if not display_name:
        raise HTTPException(status_code=422, detail="Template name cannot be blank")
    if len(display_name) > 120:
        raise HTTPException(status_code=422, detail="Template name must be 120 characters or fewer")
    custom_category = _normalize_template_category(category)
    original_name = file.filename or "template.docx"
    if not original_name.lower().endswith((".docx", ".doc")):
        raise HTTPException(status_code=415, detail="Upload a Microsoft Word .docx or .doc file")

    data = await file.read(document_templates.MAX_TEMPLATE_BYTES + 1)
    await file.close()
    try:
        data, repairs = await run_in_threadpool(template_ingestion.prepare_template, data, original_name)
        placeholders = document_templates.extract_placeholders(data)
    except document_templates.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    template = models.DocumentTemplate(
        name=display_name,
        category=custom_category,
        file_name=_safe_docx_name(original_name + "x" if original_name.lower().endswith(".doc") else original_name, "template.docx"),
        file_kind="docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        file_size=len(data),
        placeholders_json=document_templates.placeholders_to_json(placeholders),
        file_data=data,
        uploaded_by_id=current_user.id,
    )
    with _template_library_write_guard(db):
        _ensure_template_capacity(db, incoming_count=1, incoming_bytes=len(data))
        db.add(template)
        db.commit()
    db.refresh(template)
    return {**_template_payload(template), "repairs": repairs}


@app.post("/api/document-templates/import", status_code=201)
async def import_document_templates(
    file: UploadFile = File(...),
    name: str = Form(""),
    category: str = Form(""),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Import one DOCX or every usable DOCX in a ZIP source pack."""
    original_name = file.filename or "template"
    lowered = original_name.casefold()
    if lowered.endswith(".pdf"):
        await file.close()
        raise HTTPException(
            status_code=422,
            detail="PDF templates are disabled. Convert the file to a safe .docx before uploading.",
        )
    max_bytes = (
        document_templates.MAX_TEMPLATE_PACK_BYTES
        if lowered.endswith(".zip")
        else document_templates.MAX_TEMPLATE_BYTES
    )
    data = await file.read(max_bytes + 1)
    await file.close()
    if len(data) > max_bytes:
        detail = "Template packs must be 35 MB or smaller" if lowered.endswith(".zip") else "The file is too large"
        raise HTTPException(status_code=413, detail=detail)

    pack_name = re.sub(r"\s+", " ", name).strip()
    if len(pack_name) > 120:
        raise HTTPException(status_code=422, detail="Template or pack name must be 120 characters or fewer")
    custom_category = _normalize_template_category(category)

    try:
        repairs = []
        if lowered.endswith(".zip"):
            entries, skipped = await run_in_threadpool(document_templates.extract_template_pack, data, repairs=repairs)
            if not pack_name:
                pack_name = re.sub(r"\s+", " ", Path(original_name).stem).strip()
        elif lowered.endswith((".docx", ".doc")):
            data, changes = await run_in_threadpool(template_ingestion.prepare_template, data, original_name)
            if changes:
                repairs.append({"file_name": original_name, "changes": changes})
            stored_name = original_name + "x" if lowered.endswith(".doc") else original_name
            entries, skipped = [(stored_name, "docx", data)], []
        else:
            raise document_templates.TemplateValidationError("Upload a .docx, .doc, or .zip template pack.")
    except document_templates.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    created: list[models.DocumentTemplate] = []
    is_pack = lowered.endswith(".zip")
    for entry_name, kind, entry_data in entries:
        entry_stem = re.sub(r"\s+", " ", Path(entry_name).stem).strip() or "Untitled format"
        if is_pack and pack_name:
            # Long archive names often repeat the beginning of every document
            # name. Preserve the distinguishing variant text in dropdowns.
            comparison_prefix = pack_name.casefold()[:16]
            if comparison_prefix and entry_stem.casefold().startswith(comparison_prefix):
                display_name = entry_stem
            else:
                short_pack_name = pack_name[:32].rstrip(" -—(")
                available = max(1, 120 - len(short_pack_name) - 3)
                display_name = f"{short_pack_name} — {entry_stem[:available]}"
        else:
            display_name = pack_name or entry_stem
        display_name = display_name[:120].rstrip()
        placeholders = document_templates.extract_placeholders(entry_data) if kind == "docx" else []
        stored_name = _safe_file_name(entry_name, f"template.{kind}")
        content_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if kind == "docx"
            else "application/pdf"
        )
        template = models.DocumentTemplate(
            name=display_name,
            category=custom_category,
            file_name=stored_name,
            file_kind=kind,
            content_type=content_type,
            file_size=len(entry_data),
            placeholders_json=document_templates.placeholders_to_json(placeholders),
            file_data=entry_data,
            uploaded_by_id=current_user.id,
        )
        created.append(template)
    with _template_library_write_guard(db):
        _ensure_template_capacity(
            db,
            incoming_count=len(entries),
            incoming_bytes=sum(len(entry_data) for _, _, entry_data in entries),
        )
        db.add_all(created)
        db.commit()
    for template in created:
        db.refresh(template)
    return {"templates": [_template_payload(template) for template in created], "skipped": skipped, "repairs": repairs}


@app.get("/api/document-templates/{template_id}/download")
def download_document_template(
    template_id: int,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    template = db.query(models.DocumentTemplate).filter(
        models.DocumentTemplate.id == template_id
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="Document template not found")
    safe_data = _validate_stored_template(template)
    return StreamingResponse(
        io.BytesIO(safe_data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{_safe_file_name(template.file_name, "template")}"'},
    )


@app.delete("/api/document-templates/{template_id}")
def delete_document_template(
    template_id: int,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    with _template_library_write_guard(db):
        template = db.query(models.DocumentTemplate).filter(
            models.DocumentTemplate.id == template_id
        ).first()
        if not template:
            raise HTTPException(status_code=404, detail="Document template not found")
        db.delete(template)
        db.commit()
    return {"ok": True}


@app.post("/api/agreements/{agreement_id}/documents/{template_id}")
def generate_agreement_document(
    agreement_id: int,
    template_id: int,
    payload: schemas.GenerateDocumentPayload,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    agreement = crud.get_agreement(db, agreement_id)
    if not agreement:
        raise HTTPException(status_code=404, detail="Agreement not found")
    template = db.query(models.DocumentTemplate).filter(
        models.DocumentTemplate.id == template_id
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="Document template not found")
    if (getattr(template, "file_kind", None) or "docx") != "docx":
        raise HTTPException(status_code=422, detail="Reference PDFs cannot generate Word documents")
    placeholders = document_templates.placeholders_from_json(template.placeholders_json)
    if not placeholders:
        raise HTTPException(status_code=422, detail="Add at least one merge tag to this Word format before generating")

    try:
        safe_template_data = _validate_stored_template(template)
        values = document_templates.agreement_merge_values(agreement, payload.custom_fields)
        generated = document_templates.render_docx(safe_template_data, values)
    except document_templates.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    base_name = re.sub(r"\s+", "-", template.name.strip().lower())
    filename = _safe_docx_name(f"{base_name}-agreement-{agreement.id}.docx", "agreement.docx")
    return StreamingResponse(
        io.BytesIO(generated),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/agreements/stats")
def agreement_stats(
    request: Request,
    search: Optional[str] = None,
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None, ge=1, le=12),
    rent_or_sale: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    return crud.get_stats(
        db, search=search, year=year, month=month,
        rent_or_sale=rent_or_sale, col_filters=_parse_col_filters(request),
    )


@app.get("/api/reports/by-month")
def report_by_month(
    year: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    return crud.get_report_by_month(db, year=year)


def _csv_safe(value):
    """Prevent spreadsheet formula execution when exported data is opened."""
    if value is None:
        return ""
    if isinstance(value, Number):
        return value
    text_value = str(value)
    if text_value.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{text_value}"
    return text_value


def _agreement_csv_stream(
    *,
    search: Optional[str],
    year: Optional[int],
    month: Optional[int],
    rent_or_sale: Optional[str],
    col_filters: Optional[dict],
):
    """Yield the complete filtered export in bounded database/result chunks."""
    export_db = SessionLocal()
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    columns = [column.name for column in models.Agreement.__table__.columns]

    def take_buffer() -> str:
        value = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        return value

    try:
        # PostgreSQL's default READ COMMITTED level can otherwise expose a
        # different row set on every streamed chunk. Keep one read snapshot for
        # the download, while ID keyset pagination avoids OFFSET drift and its
        # increasingly expensive rescans.
        dialect_name = export_db.get_bind().dialect.name
        if dialect_name == "postgresql":
            export_db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        elif dialect_name == "sqlite":
            # Python's sqlite3 legacy transaction mode does not reliably begin
            # a transaction for SELECT statements. Start one explicitly so
            # later keyset pages see the same snapshot as the first page.
            export_db.execute(text("BEGIN"))
        writer.writerow(columns)
        yield "\ufeff" + take_buffer()
        before_id: Optional[int] = None
        chunk_size = 500
        while True:
            rows = crud.get_agreements_export_chunk(
                export_db,
                before_id=before_id,
                limit=chunk_size,
                search=search,
                year=year,
                month=month,
                rent_or_sale=rent_or_sale,
                col_filters=col_filters,
            )
            if not rows:
                break
            for row in rows:
                duration_years, duration_months = resolve_tenant_duration(
                    row.start_date,
                    row.end_date,
                    row.tenant_duration_years,
                    row.tenant_duration_months,
                )
                duration_values = {
                    "tenant_outstanding": calculate_outstanding(row),
                    "tenant_duration_years": duration_years,
                    "tenant_duration_months": duration_months,
                }
                writer.writerow([
                    _csv_safe(
                        duration_values[column]
                        if column in duration_values
                        else visible_identity_value(row, column)
                    )
                    for column in columns
                ])
            yield take_buffer()
            before_id = rows[-1].id
            if len(rows) < chunk_size:
                break
    finally:
        export_db.close()


@app.get("/api/agreements/export")
def export_csv(
    request: Request,
    search: Optional[str] = None,
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None, ge=1, le=12),
    rent_or_sale: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    filename = f"agreements-{date.today().isoformat()}.csv"
    return StreamingResponse(
        _agreement_csv_stream(
            search=search,
            year=year,
            month=month,
            rent_or_sale=rent_or_sale,
            col_filters=_parse_col_filters(request),
        ),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/agreements", response_model=list[schemas.AgreementResponse])
def list_agreements(
    request: Request,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=2000),
    search: Optional[str] = None,
    sort_by: str = Query("id"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None, ge=1, le=12),
    rent_or_sale: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    if sort_by not in crud.SORTABLE_COLUMNS:
        raise HTTPException(status_code=400, detail=f"Invalid sort column: {sort_by}")
    return crud.get_agreements(
        db, skip=skip, limit=limit, search=search,
        sort_by=sort_by, sort_dir=sort_dir,
        year=year, month=month, rent_or_sale=rent_or_sale,
        col_filters=_parse_col_filters(request),
    )


@app.get("/api/agreements/count")
def count_agreements(
    request: Request,
    search: Optional[str] = None,
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None, ge=1, le=12),
    rent_or_sale: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    return {"count": crud.get_agreements_count(
        db, search=search, year=year, month=month, rent_or_sale=rent_or_sale,
        col_filters=_parse_col_filters(request),
    )}


@app.get("/api/agreements/{id}", response_model=schemas.AgreementResponse)
def get_agreement(
    id: int,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    obj = crud.get_agreement(db, id)
    if not obj:
        raise HTTPException(status_code=404, detail="Agreement not found")
    return obj


@app.post("/api/agreements", response_model=schemas.AgreementResponse)
def create_agreement(
    data: schemas.AgreementCreate,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    try:
        return crud.create_agreement(db, data)
    except ValidationError as exc:
        detail = [
            {
                "loc": ["body", *error["loc"]],
                "msg": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors(include_url=False)
        ]
        raise HTTPException(status_code=422, detail=detail) from exc


@app.patch("/api/agreements/{id}", response_model=schemas.AgreementResponse)
def update_agreement(
    id: int,
    data: schemas.AgreementUpdate,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    try:
        obj = crud.update_agreement(db, id, data)
    except ValidationError as exc:
        detail = [
            {
                "loc": ["body", *error["loc"]],
                "msg": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors(include_url=False)
        ]
        raise HTTPException(status_code=422, detail=detail) from exc
    except crud.ConcurrentAgreementUpdateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not obj:
        raise HTTPException(status_code=404, detail="Agreement not found")
    return obj


@app.delete("/api/agreements/{id}")
def delete_agreement(
    id: int,
    db: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    if not crud.delete_agreement(db, id):
        raise HTTPException(status_code=404, detail="Agreement not found")
    return {"ok": True}


# ── Serve frontend ────────────────────────────────────────────────────────────

STATIC_DIR = Path(os.getenv("STATIC_DIR", Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"))
if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        index = STATIC_DIR / "index.html"
        if index.exists():
            return FileResponse(index)
        return {"message": "Frontend not built. Run: cd frontend && npm run build"}
