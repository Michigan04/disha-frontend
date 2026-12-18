"""Administrator pages: rules, data uploads, academic knowledge, users, audit log, settings."""
import hashlib
import logging
import uuid
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import Text, cast, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from .. import schemas
from ..database import get_db
from ..deps import admin_only, staff_any
from ..security import store_password
from ..services import academic_documents, academic_indexer, imports, records, risk, staffdata
from ..services.academic_terms import normalize_academic_term
from ..services.staffdata import audit
from .staff import rule_history

router = APIRouter(prefix="/api")
MAX_UPLOAD = 5 * 1024 * 1024
MAX_ACADEMIC_UPLOAD = 25 * 1024 * 1024
ACADEMIC_DOCUMENT_TYPES = {
    "handbook": "Handbook",
    "grading_policy": "Grading Policy",
    "academic_guidelines": "Academic Guidelines",
    "other": "Other",
}
logger = logging.getLogger(__name__)


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def run_recalculation(db: Session, detail: str, audit_text: str) -> list[dict]:
    """Recalculate risk for everyone, and record it as a job and an audit entry."""
    changes = risk.recalculate(db)
    moved = _count(len(changes), "student changed", "students changed") + " risk level" if changes else "no risk level changed"
    db.add(m.SystemJob(name="Risk recalculation", detail=f"{detail}: {moved}", status="succeeded"))
    new_high = [c for c in changes if c["to"] == "high"]
    if new_high:
        db.add(m.SystemJob(name="Alert: new High-risk students to staff", status="succeeded",
                           detail=f"{_count(len(new_high), 'student', 'students')}, sent in the app"))
    audit(db, None, "Risk recalculation", f"{audit_text}: {moved}.")
    return changes


# ---------- Rules ----------

@router.get("/rules", tags=["Rules"], summary="The rules in force and their version history")
def get_rules(_: m.User = Depends(staff_any), db: Session = Depends(get_db)):
    return {"rules": records.current_rules(db), "history": rule_history(db, staffdata.user_names(db))}


@router.post("/rules/preview", tags=["Rules"], response_model=schemas.RulesPreviewOut, response_model_by_alias=True,
             summary="Check proposed rules: problems, and which students would change level")
def preview_rules(body: schemas.RulesIn, _: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    return risk.preview(db, body.model_dump(exclude_none=True))


@router.post("/rules", tags=["Rules"], summary="Apply new rules as the next version and recalculate risk")
def apply_rules(body: schemas.RulesApplyIn, user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    nxt = body.rules.model_dump(exclude_none=True)
    problems = risk.check_rules(nxt, records.reference(db))
    if problems:
        raise HTTPException(422, {"message": "The rules have problems.", "problems": problems})
    saved = risk.apply_rules(db, nxt, body.reason.strip(), user)
    audit(db, user, "Rule change", f"Rules v{saved['version']} from {saved['effective']}. {saved['summary']} Reason: {body.reason.strip()}.",
          entity_type="rules", entity_id=saved["version"])
    changes = run_recalculation(db, f"Rules v{saved['version']}", f"Rules v{saved['version']}")
    db.commit()
    return {"rules": records.current_rules(db), "changes": changes}


# ---------- Data uploads ----------

@router.get("/imports", tags=["Imports"], summary="Import history, newest first")
def list_imports(_: m.User = Depends(staff_any), db: Session = Depends(get_db)):
    names = staffdata.user_names(db)
    return [staffdata.import_out(r, names) for r in db.scalars(select(m.DataImport).order_by(m.DataImport.created_at.desc()).limit(100)).all()]


@router.get("/imports/template/{category}", tags=["Imports"], response_class=PlainTextResponse, summary="A CSV template for an upload category")
def import_template(category: schemas.ImportCategory, _: m.User = Depends(admin_only)):
    return PlainTextResponse(imports.template(category), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="disha_template_{category}.csv"'})


@router.post("/imports/validate", tags=["Imports"], summary="Upload a CSV and check every row. Nothing is applied yet")
async def validate_import(category: schemas.ImportCategory = Form(...), file: UploadFile = File(...),
                          user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    """Returns accepted rows, and rejected rows with their line number and reason.
    Confirm with `POST /api/imports/{importId}/commit`."""
    name = file.filename or "upload.csv"
    if not name.lower().endswith(".csv"):
        raise HTTPException(422, "Choose a .csv file.")
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "That file is over 5 MB. Split it into smaller files.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "The file is not UTF-8 text. Save it as CSV (UTF-8) and try again.")
    result = imports.validate(db, text, category)
    if "error" in result:
        raise HTTPException(422, result["error"])
    row = m.DataImport(
        uploaded_by=user.id, filename=name[:255], import_type=imports.CATEGORIES[category]["type"], status=m.ImportStatus.validated,
        total_rows=result["total"], successful_rows=len(result["accepted"]), failed_rows=len(result["rejected"]),
        validated_rows={"terms": result["terms"], "rows": [{k: v for k, v in r.items() if k != "course"} for r in result["accepted"]]},
        row_errors=result["rejected"],
    )
    # Checks that were never confirmed are dropped after a day (they hold every row).
    db.execute(delete(m.DataImport).where(m.DataImport.status == m.ImportStatus.validated,
                                          m.DataImport.created_at < m.now_naive() - timedelta(days=1)))
    db.add(row)
    db.commit()
    return {"importId": str(row.id), **result}


@router.post("/imports/{import_id}/commit", tags=["Imports"], summary="Apply a checked upload, then recalculate risk")
def commit_import(import_id: uuid.UUID, user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    row = db.get(m.DataImport, import_id)
    if row is None:
        raise HTTPException(404, "Import not found.")
    if row.status != m.ImportStatus.validated:
        raise HTTPException(409, "This upload has already been applied or has failed.")
    try:
        imports.commit(db, row)
    except Exception:
        db.rollback()
        row = db.get(m.DataImport, import_id)
        row.status, row.completed_at = m.ImportStatus.failed, m.now_naive()
        db.commit()
        raise HTTPException(500, "The upload could not be applied. Nothing was changed.")
    out = staffdata.import_out(row, {user.id: user.full_name})
    audit(db, user, "Data import", f"{out['category']}, {out['term']}: {out['accepted']} rows accepted, {out['rejected']} rejected ({row.filename}).",
          entity_type="import", entity_id=row.id)
    rules = records.current_rules(db)
    changes = run_recalculation(db, f"Rules v{rules['version']}, from {row.filename}", f"After {row.filename}")
    db.commit()
    return {"import": out, "changes": changes}


# ---------- Academic knowledge ----------

def _academic_fields(title: str, document_type: str, academic_term: str) -> tuple[str, str, str]:
    title = title.strip()
    academic_term = normalize_academic_term(academic_term)
    if not title or len(title) > 255:
        raise HTTPException(422, "Enter a document title of 255 characters or fewer.")
    if document_type not in ACADEMIC_DOCUMENT_TYPES:
        raise HTTPException(422, "Choose a valid document type.")
    if not academic_term or len(academic_term) > 128:
        raise HTTPException(422, "Enter General or a specific academic term of 128 characters or fewer.")
    if document_type == "handbook" and academic_term != "General":
        raise HTTPException(422, "Student Handbooks must use General scope.")
    if document_type == "grading_policy" and academic_term == "General":
        raise HTTPException(422, "Grading Documents must be associated with a specific academic term.")
    return title, document_type, academic_term


async def _read_academic_pdf(file: UploadFile) -> tuple[bytes, str]:
    filename = PurePosixPath((file.filename or "document.pdf").replace("\\", "/")).name
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(422, "Choose a PDF file.")
    raw = await file.read(MAX_ACADEMIC_UPLOAD + 1)
    if len(raw) > MAX_ACADEMIC_UPLOAD:
        raise HTTPException(413, "That PDF is over 25 MB.")
    return raw, filename[:255]


def _academic_document_out(document: m.AcademicDocument) -> dict:
    return {
        "id": str(document.id),
        "title": document.title,
        "documentType": document.category,
        "academicTerm": normalize_academic_term(document.academic_term),
        "version": document.version,
        "status": document.status,
        "active": document.is_active,
        "archived": document.archived_at is not None,
        "createdAt": document.created_at,
        "pageCount": document.page_count,
        "chunkCount": document.chunk_count,
        "errorMessage": document.error_message,
    }


def _academic_version(
    db: Session,
    title: str,
    document_type: str,
    academic_term: str,
    exclude_id: uuid.UUID | None = None,
    logical_document_id: uuid.UUID | None = None,
) -> int:
    academic_term = normalize_academic_term(academic_term)
    filters = (
        [m.AcademicDocument.logical_document_id == logical_document_id]
        if logical_document_id is not None
        else [
            func.lower(m.AcademicDocument.title) == title.lower(),
            m.AcademicDocument.category == document_type,
            m.AcademicDocument.academic_term == academic_term,
        ]
    )
    if exclude_id is not None:
        filters.append(m.AcademicDocument.id != exclude_id)
    current = db.scalar(select(func.max(m.AcademicDocument.version)).where(*filters))
    return (current or 0) + 1


def _academic_logical_document_id(
    db: Session,
    title: str,
    document_type: str,
    academic_term: str,
    exclude_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    filters = [
        func.lower(m.AcademicDocument.title) == title.lower(),
        m.AcademicDocument.category == document_type,
        m.AcademicDocument.academic_term == normalize_academic_term(academic_term),
    ]
    if exclude_id is not None:
        filters.append(m.AcademicDocument.id != exclude_id)
    document = db.scalar(
        select(m.AcademicDocument)
        .where(*filters)
        .order_by(m.AcademicDocument.version, m.AcademicDocument.created_at)
    )
    if document is None:
        return None
    return getattr(document, "logical_document_id", None) or document.id


def _replacement_document(
    db: Session,
    document_id: uuid.UUID | None,
    title: str,
    document_type: str,
    academic_term: str,
) -> m.AcademicDocument | None:
    if document_id is None:
        return None
    document = db.get(m.AcademicDocument, document_id)
    if document is None:
        raise HTTPException(404, "Academic document not found.")
    if (
        document.title.casefold() != title.casefold()
        or document.category != document_type
        or normalize_academic_term(document.academic_term) != academic_term
    ):
        raise HTTPException(
            409,
            "Version metadata must match the selected academic document.",
        )
    return document


def _reject_duplicate_academic_pdf(
    db: Session,
    sha256: str,
    replace_document_id: uuid.UUID | None,
) -> None:
    duplicate_query = select(m.AcademicDocument).where(
        m.AcademicDocument.sha256 == sha256,
        m.AcademicDocument.status != "failed",
    )
    if replace_document_id is not None:
        duplicate_query = duplicate_query.where(
            m.AcademicDocument.id != replace_document_id
        )
    duplicate = db.scalar(duplicate_query)
    if (
        duplicate
        and duplicate.status != "failed"
        and duplicate.id != replace_document_id
    ):
        raise HTTPException(
            409,
            f"This PDF is already listed as '{duplicate.title}' (version {duplicate.version}, {duplicate.status}).",
        )


def _failed_academic_pdf(
    db: Session,
    sha256: str,
    logical_document_id: uuid.UUID | None = None,
) -> m.AcademicDocument | None:
    failed_query = select(m.AcademicDocument).where(
        m.AcademicDocument.sha256 == sha256,
        m.AcademicDocument.status == "failed",
    )
    if logical_document_id is not None:
        failed_query = failed_query.where(
            m.AcademicDocument.logical_document_id == logical_document_id
        )
    failed = db.scalar(failed_query)
    return failed if failed and failed.status == "failed" else None


def _activate_academic_document(
    db: Session,
    user: m.User,
    document: m.AcademicDocument,
    *,
    archive_logical_versions: bool = False,
) -> None:
    document.academic_term = normalize_academic_term(document.academic_term)
    if document.status != "ready" or document.archived_at is not None:
        raise HTTPException(409, "Only ready, non-archived documents can be activated.")
    if document.category == "handbook" and document.academic_term != "General":
        raise HTTPException(409, "Student Handbooks must use General scope.")
    if document.category == "grading_policy" and document.academic_term == "General":
        raise HTTPException(409, "Grading Documents must be associated with a specific academic term.")

    if archive_logical_versions:
        previous_documents = {
            previous.id: previous
            for previous in db.scalars(
                select(m.AcademicDocument).where(
                    m.AcademicDocument.id != document.id,
                    m.AcademicDocument.logical_document_id
                    == document.logical_document_id,
                )
            ).all()
        }
    else:
        previous_documents = {}
    if document.category in ("handbook", "grading_policy"):
        previous_filters = [
            m.AcademicDocument.id != document.id,
            m.AcademicDocument.category == document.category,
            m.AcademicDocument.is_active.is_(True),
            m.AcademicDocument.archived_at.is_(None),
        ]
        if document.category == "grading_policy":
            previous_filters.append(
                m.AcademicDocument.academic_term == document.academic_term
            )
        previous_documents.update({
            previous.id: previous
            for previous in db.scalars(
                select(m.AcademicDocument).where(*previous_filters)
            ).all()
        })

    archived_at = m.now_tz()
    for previous in previous_documents.values():
        if previous.is_active or previous.archived_at is None:
            previous.is_active = False
            previous.archived_at = archived_at
            audit(
                db,
                user,
                "Academic document",
                f"{previous.title} v{previous.version} archived when {document.title} v{document.version} was activated.",
                entity_type="academic_document",
                entity_id=previous.id,
            )
    if previous_documents:
        db.flush()
    document.is_active = True


@router.get(
    "/admin/academic-documents",
    tags=["Admin"],
    summary="List academic knowledge documents",
)
def list_academic_documents(
    _: m.User = Depends(admin_only),
    db: Session = Depends(get_db),
):
    documents = db.scalars(
        select(m.AcademicDocument).order_by(m.AcademicDocument.created_at.desc())
    ).all()
    return [_academic_document_out(document) for document in documents]


@router.post(
    "/admin/academic-documents/preview",
    tags=["Admin"],
    summary="Preview extracted PDF text before indexing",
)
async def preview_academic_document(
    title: str = Form(...),
    document_type: str = Form(...),
    academic_term: str = Form(...),
    replace_document_id: uuid.UUID | None = Form(None),
    file: UploadFile = File(...),
    _: m.User = Depends(admin_only),
    db: Session = Depends(get_db),
):
    title, document_type, academic_term = _academic_fields(title, document_type, academic_term)
    replacement = _replacement_document(
        db, replace_document_id, title, document_type, academic_term
    )
    raw, filename = await _read_academic_pdf(file)
    sha256 = hashlib.sha256(raw).hexdigest()
    _reject_duplicate_academic_pdf(db, sha256, replace_document_id)
    replacement_root_id = (
        getattr(replacement, "logical_document_id", None) or replacement.id
        if replacement is not None
        else None
    )
    failed = _failed_academic_pdf(db, sha256, replacement_root_id)
    try:
        pages = academic_documents.extract_pdf_pages(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    text = "\n\n".join(f"[Page {page.page_number}]\n{page.text}" for page in pages)
    return {
        "filename": filename,
        "sha256": sha256,
        "pageCount": max(page.page_number for page in pages),
        "previewText": text[:8000],
        "truncated": len(text) > 8000,
        "replacementDocumentId": (
            str(replace_document_id) if replace_document_id is not None else None
        ),
        "retryingFailedDocument": (
            str(failed.id) if failed else None
        ),
    }


@router.post(
    "/admin/academic-documents/index",
    tags=["Admin"],
    status_code=201,
    summary="Index a PDF after an administrator confirms its preview",
)
async def index_academic_document(
    title: str = Form(...),
    document_type: str = Form(...),
    academic_term: str = Form(...),
    expected_sha256: str = Form(...),
    replace_document_id: uuid.UUID | None = Form(None),
    file: UploadFile = File(...),
    user: m.User = Depends(admin_only),
    db: Session = Depends(get_db),
):
    title, document_type, academic_term = _academic_fields(title, document_type, academic_term)
    replacement = _replacement_document(
        db, replace_document_id, title, document_type, academic_term
    )
    raw, filename = await _read_academic_pdf(file)
    sha256 = hashlib.sha256(raw).hexdigest()
    if sha256 != expected_sha256:
        raise HTTPException(409, "The selected PDF changed after preview. Preview it again before indexing.")
    _reject_duplicate_academic_pdf(db, sha256, replace_document_id)

    replacement_root_id = (
        getattr(replacement, "logical_document_id", None) or replacement.id
        if replacement is not None
        else None
    )
    existing = _failed_academic_pdf(db, sha256, replacement_root_id)
    existing_same_version = existing and (
        existing.title.casefold() == title.casefold()
        and existing.category == document_type
        and normalize_academic_term(existing.academic_term) == academic_term
    )
    existing_root_id = (
        getattr(existing, "logical_document_id", None) or existing.id
        if existing is not None
        else None
    )
    is_retry_of_version = (
        existing is not None
        and existing.status == "failed"
        and existing_same_version
        and (
            replacement_root_id is None
            or replacement_root_id == existing_root_id
        )
    )
    logical_document_id = replacement_root_id or (
        existing_root_id if is_retry_of_version else None
    ) or _academic_logical_document_id(
        db,
        title,
        document_type,
        academic_term,
        exclude_id=existing.id if existing else None,
    )
    # A brand-new document starts its own version chain: its id is the chain id.
    new_chain = logical_document_id is None
    if new_chain:
        logical_document_id = uuid.uuid4()

    if is_retry_of_version:
        version = existing.version
    elif replacement is not None:
        version = _academic_version(
            db,
            title,
            document_type,
            academic_term,
            logical_document_id=logical_document_id,
        )
    else:
        version = _academic_version(
            db,
            title,
            document_type,
            academic_term,
            exclude_id=existing.id if existing else None,
        )
    try:
        document = academic_indexer.index_academic_pdf(
            db,
            raw,
            title=title,
            filename=filename,
            uploaded_by=user.id,
            category=document_type,
            academic_term=academic_term,
            version=version,
            # None: the indexer makes the new document the root of its own chain.
            logical_document_id=None if new_chain else logical_document_id,
            replace_document_id=replace_document_id,
        )
    except academic_indexer.DuplicateAcademicDocumentError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("Academic PDF indexing failed")
        failed = _failed_academic_pdf(db, sha256, logical_document_id)
        if failed is None:
            failed = m.AcademicDocument(
                # A failed first version is the root of its own chain, so it takes the
                # chain id (the foreign key needs a row with that id).
                id=logical_document_id if new_chain else uuid.uuid4(),
                logical_document_id=logical_document_id,
                title=title,
                filename=filename,
                sha256=sha256,
                version=version,
                category=document_type,
                academic_term=academic_term,
                status="failed",
                is_active=False,
                uploaded_by=user.id,
                error_message=str(exc)[:2000],
            )
        else:
            failed.title = title
            failed.filename = filename
            failed.version = version
            failed.logical_document_id = logical_document_id
            failed.category = document_type
            failed.academic_term = academic_term
            failed.status = "failed"
            failed.is_active = False
            failed.uploaded_by = user.id
            failed.error_message = str(exc)[:2000]
        db.add(failed)
        audit(
            db,
            user,
            "Academic document indexing",
            f"{title} v{version} failed: {failed.error_message}",
            entity_type="academic_document",
            entity_id=failed.id,
        )
        db.commit()
        raise HTTPException(
            500,
            f"Indexing failed: {failed.error_message} The failure is recorded in Academic Knowledge.",
        ) from exc

    if replacement is not None:
        try:
            _activate_academic_document(
                db, user, document, archive_logical_versions=True
            )
            db.commit()
            db.refresh(document)
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                409,
                "The new version was indexed but could not be activated because another document in this scope changed concurrently. The previous version remains available.",
            ) from exc
        except Exception:
            db.rollback()
            logger.exception("Academic document version activation failed")
            raise HTTPException(
                500,
                "The new version was indexed but could not be activated. The previous version remains available; retry activation from the document list.",
            ) from exc

    audit(
        db,
        user,
        "Academic document indexing",
        f"{title} v{version} indexed ({document_type}, {academic_term}).",
        entity_type="academic_document",
        entity_id=document.id,
    )
    db.commit()
    db.refresh(document)
    return _academic_document_out(document)


@router.patch(
    "/admin/academic-documents/{document_id}",
    tags=["Admin"],
    summary="Activate or archive an academic knowledge document",
)
def update_academic_document(
    document_id: uuid.UUID,
    body: schemas.AcademicDocumentState,
    user: m.User = Depends(admin_only),
    db: Session = Depends(get_db),
):
    if body.active is None and body.archived is None:
        raise HTTPException(422, "Choose whether to activate or archive this document.")
    if body.active is True and body.archived is True:
        raise HTTPException(422, "An archived document cannot be activated.")

    document = db.get(m.AcademicDocument, document_id)
    if document is None:
        raise HTTPException(404, "Academic document not found.")
    if body.active is True and (
        document.status != "ready" or document.archived_at is not None
    ):
        raise HTTPException(409, "Only ready, non-archived documents can be activated.")
    if body.archived is True:
        document.archived_at = m.now_tz()
        document.is_active = False
    elif body.archived is False:
        document.archived_at = None
    if body.active is not None:
        if body.active:
            _activate_academic_document(db, user, document)
        else:
            document.is_active = False

    action = "archived" if body.archived is True else "activated" if body.active is True else "updated"
    audit(
        db,
        user,
        "Academic document",
        f"{document.title} v{document.version} {action}.",
        entity_type="academic_document",
        entity_id=document.id,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            409,
            "Another document in this scope was activated concurrently. Refresh and try again.",
        ) from exc
    db.refresh(document)
    return _academic_document_out(document)


# ---------- Users ----------

@router.get("/admin/users", tags=["Admin"], summary="Staff accounts")
def list_users(_: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    return [staffdata.account_out(u) for u in db.scalars(select(m.User).where(m.User.role != m.UserRole.student).order_by(m.User.created_at)).all()]


@router.post("/admin/users", tags=["Admin"], status_code=201, summary="Create a staff account")
def create_user(body: schemas.UserCreate, user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    email = body.email
    if db.scalar(select(m.User.id).where(func.lower(m.User.email) == email)):
        raise HTTPException(409, "An account with this email already exists.")
    course = db.scalar(select(m.Course).where(m.Course.slug == body.courseId)) if body.courseId else None
    if body.courseId and course is None:
        raise HTTPException(422, f"Unknown course: {body.courseId}")
    if body.role == "instructor" and course is None:
        raise HTTPException(422, "Choose the course this instructor teaches.")
    new = m.User(email=email, full_name=body.name.strip(), role=records.ROLE_IN[body.role], password_hash=store_password(body.password))
    new.staff_profile = m.StaffProfile(title=body.title, capacity=body.capacity, course_id=course.id if course else None)
    db.add(new)
    db.flush()
    audit(db, user, "Access", f"{new.full_name}: account created with role {body.role}.", entity_type="user", entity_id=new.id)
    db.commit()
    return staffdata.account_out(new)


@router.patch("/admin/users/{user_id}", tags=["Admin"], summary="Change a staff member's role, or deactivate or reactivate the account")
def update_user(user_id: uuid.UUID, body: schemas.UserPatch, user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    target = db.get(m.User, user_id)
    if target is None or target.role == m.UserRole.student:
        raise HTTPException(404, "User not found.")
    if target.id == user.id:
        raise HTTPException(409, "You cannot change your own role or deactivate your own account.")
    if body.role == "student":
        raise HTTPException(422, "A staff account cannot be turned into a student account.")
    if body.role and records.ROLE_IN[body.role] != target.role:
        before = records.ROLE_OUT[target.role]
        target.role = records.ROLE_IN[body.role]
        audit(db, user, "Access", f"{target.full_name}: role changed from {before} to {body.role}.", entity_type="user",
              entity_id=target.id, before={"role": before}, after={"role": body.role})
    if body.active is not None and body.active != target.is_active:
        target.is_active = body.active
        audit(db, user, "Access", f"{target.full_name}: account {'reactivated' if body.active else 'deactivated'}.",
              entity_type="user", entity_id=target.id)
    db.commit()
    return staffdata.account_out(target)


# ---------- Audit, settings, jobs ----------

@router.get("/admin/audit", tags=["Admin"], summary="Audit log, newest first")
def audit_log(
    action: str | None = None, actor: str | None = Query(None, description="User id"),
    student: str | None = Query(None, description="Student id"), search: str | None = None,
    since: datetime | None = None, until: datetime | None = None,
    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
    _: m.User = Depends(admin_only), db: Session = Depends(get_db),
):
    q = select(m.AuditLog)
    if action:
        q = q.where(m.AuditLog.action == action)
    if actor:
        q = q.where(m.AuditLog.actor_user_id == uuid.UUID(actor))
    if student:
        q = q.where(m.AuditLog.entity_type == "student", m.AuditLog.entity_id == student)
    if since:
        q = q.where(m.AuditLog.created_at >= since.replace(tzinfo=None))
    if until:
        q = q.where(m.AuditLog.created_at <= until.replace(tzinfo=None))
    if search:
        like = f"%{search.strip()}%"
        actors = select(m.User.id).where(m.User.full_name.ilike(like))
        q = q.where(m.AuditLog.action.ilike(like) | cast(m.AuditLog.after_data, Text).ilike(like)
                    | m.AuditLog.actor_user_id.in_(actors))
    # Count and page in the database, not in Python: the log grows with every sign-in.
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    names = staffdata.user_names(db)
    page = db.scalars(q.order_by(m.AuditLog.created_at.desc()).offset(offset).limit(limit)).all()
    return {"total": total, "items": [staffdata.audit_out(a, names) for a in page]}


@router.put("/admin/settings/llm", tags=["Admin"], summary="Switch the language model for student messages on or off")
def set_llm(body: schemas.LlmIn, user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    records.set_setting(db, "llm_enabled", body.enabled, user.id)
    audit(db, user, "Setting", "Language model for student messages switched on." if body.enabled else
          "Language model for student messages switched off: students now see the rule-based reasons.", entity_type="setting", entity_id="llm_enabled")
    db.commit()
    return {"enabled": body.enabled}


@router.put("/admin/ai-samples/{sample_id}", tags=["Admin"], summary="Flag a sample AI message as wrong, or clear the flag")
def flag_ai_sample(sample_id: int, body: schemas.FlagIn, user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    samples = [dict(x) for x in records.get_setting(db, "ai_review_samples", []) or []]
    sample = next((x for x in samples if x.get("id") == sample_id), None)
    if sample is None:
        raise HTTPException(404, "Sample message not found.")
    sample["flagged"] = body.flagged
    records.set_setting(db, "ai_review_samples", samples, user.id)
    audit(db, user, "AI review", f"Sample message {'flagged' if body.flagged else 'unflagged'}: {sample['to']}",
          entity_type="setting", entity_id="ai_review_samples")
    db.commit()
    return sample


@router.get("/admin/jobs", tags=["Admin"], summary="Recent system jobs")
def jobs(_: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    return [staffdata.job_out(j) for j in db.scalars(select(m.SystemJob).order_by(m.SystemJob.run_at.desc()).limit(50)).all()]


@router.post("/admin/recalculate", tags=["Admin"], summary="Recalculate every student's risk now")
def recalculate(user: m.User = Depends(admin_only), db: Session = Depends(get_db)):
    rules = records.current_rules(db)
    changes = run_recalculation(db, f"Rules v{rules['version']}, started by {user.full_name}", f"Started by {user.full_name}")
    db.commit()
    return {"changes": changes}
