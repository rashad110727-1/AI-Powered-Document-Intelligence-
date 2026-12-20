import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DB_PATH = Path(os.getenv("DB_PATH", "data/doc_intel.db"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size INTEGER DEFAULT 0,
                file_hash TEXT,
                page_count INTEGER DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT,
                raw_text TEXT DEFAULT '',
                extracted_json TEXT,
                spreadsheet_rows_json TEXT,
                invoice_number TEXT,
                invoice_date TEXT,
                supplier_name TEXT,
                customer_name TEXT,
                subtotal REAL,
                tax REAL,
                total REAL,
                currency TEXT,
                needs_review INTEGER DEFAULT 0,
                processing_time_ms REAL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS validation_errors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                rule_code TEXT NOT NULL,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS processing_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                details TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS embeddings (
                document_id INTEGER PRIMARY KEY,
                vector_json TEXT NOT NULL,
                model_name TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def create_document(
    filename: str,
    file_path: str,
    file_type: str,
    file_size: int,
    file_hash: str,
) -> int:
    now = _utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO documents (filename, file_path, file_type, file_size, file_hash, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (filename, file_path, file_type, file_size, file_hash, now, now),
        )
        doc_id = cur.lastrowid
        conn.execute(
            "INSERT INTO processing_history (document_id, event_type, details, created_at) VALUES (?, ?, ?, ?)",
            (doc_id, "uploaded", f"Uploaded {filename} ({file_size} bytes)", now),
        )
        conn.commit()
        return doc_id
    finally:
        conn.close()


def log_history(document_id: int, event_type: str, details: str = "") -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO processing_history (document_id, event_type, details, created_at) VALUES (?, ?, ?, ?)",
            (document_id, event_type, details, _utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def update_document(document_id: int, fields: Dict[str, Any]) -> None:
    if not fields:
        return
    fields = dict(fields)
    fields["updated_at"] = _utc_now()
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [document_id]
    conn = get_conn()
    try:
        conn.execute(f"UPDATE documents SET {cols} WHERE id = ?", vals)
        conn.commit()
    finally:
        conn.close()


def replace_validation_errors(document_id: int, errors: List[Dict[str, str]]) -> None:
    now = _utc_now()
    conn = get_conn()
    try:
        conn.execute("DELETE FROM validation_errors WHERE document_id = ?", (document_id,))
        for err in errors:
            conn.execute(
                """
                INSERT INTO validation_errors (document_id, rule_code, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (document_id, err["rule_code"], err["severity"], err["message"], now),
            )
        needs_review = 1 if any(e["severity"] in ("error", "warning") for e in errors) else 0
        conn.execute(
            "UPDATE documents SET needs_review = ?, updated_at = ? WHERE id = ?",
            (needs_review, now, document_id),
        )
        conn.commit()
    finally:
        conn.close()


def save_embedding(document_id: int, vector: List[float], model_name: str) -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO embeddings (document_id, vector_json, model_name, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(document_id) DO UPDATE SET
                vector_json = excluded.vector_json,
                model_name = excluded.model_name,
                updated_at = excluded.updated_at
            """,
            (document_id, json.dumps(vector), model_name, _utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def get_document_full(document_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        if not row:
            return None
        doc = dict(row)
        doc["extracted"] = json.loads(doc["extracted_json"]) if doc.get("extracted_json") else None
        doc["spreadsheet_rows"] = (
            json.loads(doc["spreadsheet_rows_json"]) if doc.get("spreadsheet_rows_json") else []
        )
        errs = conn.execute(
            "SELECT id, rule_code, severity, message, created_at FROM validation_errors WHERE document_id = ? ORDER BY id",
            (document_id,),
        ).fetchall()
        doc["validation_errors"] = [dict(e) for e in errs]
        hist = conn.execute(
            "SELECT id, event_type, details, created_at FROM processing_history WHERE document_id = ? ORDER BY id DESC",
            (document_id,),
        ).fetchall()
        doc["history"] = [dict(h) for h in hist]
        return doc
    finally:
        conn.close()
