import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.database import create_document, init_db, update_document
from app.main import app
from app.processor import process_document, process_spreadsheet
from app.validator import validate_invoice


@pytest.fixture(autouse=True)
def setup_temp_db(tmp_path, monkeypatch):
    import app.database as db_mod
    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "test.db")
    init_db()


def test_spreadsheet_multi_sheet_parsing(tmp_path: Path):
    xlsx = tmp_path / "sample.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as writer:
        pd.DataFrame([{"invoice_number": "INV-1", "total": 110}]).to_excel(writer, sheet_name="Jan", index=False)
        pd.DataFrame([{"invoice_number": "INV-2", "total": 220}]).to_excel(writer, sheet_name="Feb", index=False)

    res = process_spreadsheet(str(xlsx))
    assert res["page_count"] == 2
    assert len(res["spreadsheet_rows"]) == 2
    assert "INV-1" in res["raw_text"] and "INV-2" in res["raw_text"]


def test_corrupted_pdf_raises_error(tmp_path: Path):
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"NOT_A_REAL_PDF")
    with pytest.raises(ValueError):
        process_document(str(bad_pdf))


def test_validation_detects_missing_and_total_mismatch():
    extracted = {
        "invoice_number": "INV-99",
        "invoice_date": None,
        "supplier_name": "Acme Ltd",
        "currency": "USD",
        "subtotal": 100.0,
        "tax": 10.0,
        "total": 125.0,
        "line_items": [{"description": "Item A", "amount": 90.0}],
    }
    errors = validate_invoice(document_id=1, extracted=extracted, file_type="pdf")
    codes = {e["rule_code"] for e in errors}
    assert "MISSING_FIELD" in codes
    assert "TOTAL_MISMATCH" in codes
    assert "LINE_ITEMS_SUBTOTAL_MISMATCH" in codes


def test_api_health_and_upload_rejection():
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200

    res = client.post(
        "/api/documents/upload",
        files=[("files", ("malware.exe", b"abc", "application/octet-stream"))],
    )
    assert res.status_code == 200
    assert res.json()["uploaded"][0]["status"] == "rejected"


def test_api_manual_correction_flow():
    doc_id = create_document("inv.pdf", "/tmp/inv.pdf", "pdf", 100, "hash1")
    update_document(
        doc_id,
        {
            "status": "completed",
            "extracted_json": json.dumps(
                {
                    "invoice_number": "INV-5",
                    "invoice_date": "2026-12-01",
                    "supplier_name": "X",
                    "currency": "USD",
                    "subtotal": 100,
                    "tax": 10,
                    "total": 120,
                    "line_items": [],
                }
            ),
        },
    )
    client = TestClient(app)
    res = client.patch(f"/api/documents/{doc_id}/correct", json={"total": 110})
    assert res.status_code == 200
    assert res.json()["total"] == 110
    assert res.json()["needs_review"] == 0
