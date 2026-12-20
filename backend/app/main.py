import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv()

from app.database import (
    create_document,
    get_conn,
    get_document_full,
    init_db,
    log_history,
    replace_validation_errors,
    save_embedding,
    update_document,
)
from app.extractor import extract_invoice_data, generate_embedding
from app.processor import SUPPORTED_EXTENSIONS, process_document
from app.search import keyword_search, semantic_search
from app.validator import run_cross_verification, validate_invoice

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "data/uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="AI-Powered Document Intelligence API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    init_db()


def _process_pipeline_task(doc_id: int, file_path: str) -> None:
    """Runs OCR/parsing, AI extraction, validation, and embedding in the background."""
    start = time.perf_counter()
    update_document(doc_id, {"status": "processing", "error_message": None})
    log_history(doc_id, "processing_started", "Background worker started.")

    try:
        parsed = process_document(file_path)
        raw_text = parsed["raw_text"]
        file_type = parsed["file_type"]
        spreadsheet_rows = parsed["spreadsheet_rows"]

        if file_type in ("pdf", "image"):
            extracted_model = extract_invoice_data(raw_text)
            extracted_dict = extracted_model.model_dump()
        else:
            extracted_dict = {
                "invoice_number": None,
                "invoice_date": None,
                "supplier_name": None,
                "customer_name": None,
                "currency": None,
                "subtotal": None,
                "tax": None,
                "total": None,
                "line_items": [],
                "uncertainty_notes": f"Parsed {len(spreadsheet_rows)} spreadsheet rows.",
            }

        errors = validate_invoice(doc_id, extracted_dict, file_type=file_type)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)

        update_document(
            doc_id,
            {
                "status": "completed",
                "page_count": parsed["page_count"],
                "raw_text": raw_text,
                "extracted_json": json.dumps(extracted_dict),
                "spreadsheet_rows_json": json.dumps(spreadsheet_rows),
                "invoice_number": extracted_dict.get("invoice_number"),
                "invoice_date": extracted_dict.get("invoice_date"),
                "supplier_name": extracted_dict.get("supplier_name"),
                "customer_name": extracted_dict.get("customer_name"),
                "subtotal": extracted_dict.get("subtotal"),
                "tax": extracted_dict.get("tax"),
                "total": extracted_dict.get("total"),
                "currency": extracted_dict.get("currency"),
                "processing_time_ms": elapsed_ms,
                "error_message": None,
            },
        )
        replace_validation_errors(doc_id, errors)

        embed_text = (
            f"{extracted_dict.get('invoice_number') or ''} "
            f"{extracted_dict.get('supplier_name') or ''} "
            f"{extracted_dict.get('customer_name') or ''} "
            f"{raw_text[:2000]}"
        )
        vec, model_name = generate_embedding(embed_text)
        save_embedding(doc_id, vec, model_name)

        log_history(doc_id, "completed", f"Processed in {elapsed_ms} ms; {len(errors)} validation flag(s).")
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        update_document(
            doc_id,
            {"status": "failed", "error_message": str(exc), "processing_time_ms": elapsed_ms},
        )
        log_history(doc_id, "failed", str(exc))


class CorrectionPayload(BaseModel):
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    currency: Optional[str] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: Optional[float] = None
    line_items: Optional[List[Dict[str, Any]]] = None


@app.get("/api/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/api/documents/upload")
async def upload_documents(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
) -> Dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    uploaded = []
    for file in files:
        ext = Path(file.filename or "").suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            uploaded.append({"filename": file.filename, "status": "rejected", "reason": f"Unsupported format: {ext}"})
            continue

        content = await file.read()
        file_hash = hashlib.sha256(content).hexdigest()
        safe_name = f"{file_hash[:12]}_{Path(file.filename).name}"
        dest = UPLOAD_DIR / safe_name
        dest.write_bytes(content)

        doc_id = create_document(
            filename=file.filename,
            file_path=str(dest),
            file_type=ext.lstrip("."),
            file_size=len(content),
            file_hash=file_hash,
        )
        background_tasks.add_task(_process_pipeline_task, doc_id, str(dest))
        uploaded.append({"id": doc_id, "filename": file.filename, "status": "pending"})

    return {"uploaded": uploaded}


@app.get("/api/documents")
def list_documents(
    q: Optional[str] = None,
    status: Optional[str] = None,
    needs_review: Optional[bool] = None,
    min_total: Optional[float] = None,
    max_total: Optional[float] = None,
) -> Dict[str, Any]:
    docs = keyword_search(q=q, status=status, needs_review=needs_review, min_total=min_total, max_total=max_total)
    return {"documents": docs, "count": len(docs)}


@app.get("/api/documents/search")
def search_documents(
    q: str = Query(..., min_length=1),
    mode: str = Query("semantic", pattern="^(semantic|keyword)$"),
    top_k: int = Query(10, ge=1, le=50),
) -> Dict[str, Any]:
    results = semantic_search(q, top_k=top_k) if mode == "semantic" else keyword_search(q=q)
    return {"mode": mode, "query": q, "results": results, "count": len(results)}


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: int) -> Dict[str, Any]:
    doc = get_document_full(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


@app.get("/api/documents/{doc_id}/status")
def get_document_status(doc_id: int) -> Dict[str, Any]:
    doc = get_document_full(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {
        "id": doc["id"],
        "filename": doc["filename"],
        "status": doc["status"],
        "needs_review": bool(doc["needs_review"]),
        "error_message": doc["error_message"],
        "processing_time_ms": doc["processing_time_ms"],
    }


@app.patch("/api/documents/{doc_id}/correct")
def correct_document(doc_id: int, payload: CorrectionPayload) -> Dict[str, Any]:
    doc = get_document_full(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    extracted = doc.get("extracted") or {}
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        extracted[k] = v

    db_fields = {"extracted_json": json.dumps(extracted)}
    for col in ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]:
        if col in updates:
            db_fields[col] = updates[col]

    update_document(doc_id, db_fields)
    errors = validate_invoice(doc_id, extracted, file_type=doc["file_type"])
    replace_validation_errors(doc_id, errors)
    log_history(doc_id, "manual_correction", f"Updated fields: {', '.join(updates.keys())}")
    return get_document_full(doc_id)


@app.post("/api/documents/{doc_id}/reprocess")
def reprocess_document(doc_id: int, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    doc = get_document_full(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not Path(doc["file_path"]).exists():
        raise HTTPException(status_code=404, detail="Original file missing on disk.")

    update_document(doc_id, {"status": "pending", "error_message": None})
    log_history(doc_id, "reprocess_queued", "Manual reprocessing requested.")
    background_tasks.add_task(_process_pipeline_task, doc_id, doc["file_path"])
    return {"id": doc_id, "status": "pending"}


@app.post("/api/cross-verify")
def cross_verify() -> Dict[str, Any]:
    return run_cross_verification()


@app.get("/api/stats")
def stats() -> Dict[str, Any]:
    conn = get_conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        completed = conn.execute("SELECT COUNT(*) FROM documents WHERE status='completed'").fetchone()[0]
        failed = conn.execute("SELECT COUNT(*) FROM documents WHERE status='failed'").fetchone()[0]
        needs_review = conn.execute("SELECT COUNT(*) FROM documents WHERE needs_review=1").fetchone()[0]
        return {
            "total": total,
            "completed": completed,
            "failed": failed,
            "pending_or_processing": total - completed - failed,
            "needs_review": needs_review,
        }
    finally:
        conn.close()
