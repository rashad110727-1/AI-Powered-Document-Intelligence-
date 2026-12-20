# AI-Powered Document Intelligence System

Automated document processing pipeline supporting PDF (digital & scanned, memory-safe page triage), images (JPG/PNG/TIFF with OpenCV preprocessing + Tesseract OCR), Excel (multi-sheet XLSX/XLS), and CSV files.

## Architecture Overview

    Next.js Frontend -> REST API (FastAPI Backend) -> BackgroundTasks
      -> Doc Processor (PyMuPDF / OpenCV / Tesseract / Pandas)
      -> Google Gemini Structured Output
      -> Validator & Cross-Verifier
      -> SQLite WAL (documents + validation_errors + processing_history + embeddings)

## Database Schema

| Table | Key Columns | Purpose |
| ----- | ----------- | ------- |
| `documents` | `id`, `filename`, `file_path`, `file_type`, `file_hash`, `page_count`, `status`, `raw_text`, `extracted_json`, `spreadsheet_rows_json`, `invoice_number`, `total`, `needs_review`, `processing_time_ms` | Stores metadata, extracted content, structured JSON, and status |
| `validation_errors` | `id`, `document_id` (FK), `rule_code`, `severity`, `message`, `created_at` | Stores missing fields, calculation mismatches, and duplicate flags |
| `processing_history` | `id`, `document_id` (FK), `event_type`, `details`, `created_at` | Audit log for upload, processing, corrections, and reprocessing |
| `embeddings` | `document_id` (PK, FK), `vector_json`, `model_name`, `updated_at` | Vector storage for semantic search |

## Design Decisions

To ensure rapid local reproducibility without external infrastructure dependencies within the 5-day window, this implementation uses **FastAPI `BackgroundTasks`**, **SQLite (WAL mode)**, and **cosine-similarity search over Gemini embeddings** (with a local hash fallback). For production scale, the background task runner can be swapped for Celery/Redis or BullMQ and SQLite migrated to PostgreSQL with `pgvector`.

## Setup Instructions

### Backend

    cd backend
    py -3.12 -m venv venv
    .\venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    # Add your GEMINI_API_KEY in backend/.env
    uvicorn app.main:app --reload --port 8000

API documentation: `http://localhost:8000/docs`

### Frontend

    cd frontend
    npm install
    npm run dev

Web interface: `http://localhost:3000`

## Testing & Evaluation

    cd backend
    .\venv\Scripts\Activate.ps1
    python -m pytest -v
    python evaluate.py

## AI Prompts & Disclosure

### System Prompt (`backend/app/extractor.py`)

> You are a strict financial document extraction engine. Extract invoice details ONLY from the provided document text. Never guess, fabricate, or calculate missing values. If any field is absent, illegible, or uncertain, return null for that field. Preserve numbers accurately without currency symbols. Keep uncertainty_notes short and factual when fields are missing or ambiguous.
> ## Evaluation Report (Actual Measured)

Evaluated using `python evaluate.py` against a labeled test dataset of 2 valid invoice PDFs and 1 intentionally corrupted PDF:

| Metric | Result |
| ------ | ------ |
| **Total Documents** | 3 |
| **Success Rate** | 2/3 (66.7%) |
| **Failure Rate** | 1/3 (33.3% — expected failure on corrupted PDF) |
| **Field Extraction Accuracy** | 12/12 (100.0%) |
| **Avg Processing Time** | 1106.1 ms (~1.1s per valid document) |

* **inv_001.pdf:** `[OK]` — 1148.3 ms
* **inv_002.pdf:** `[OK]` — 1064.0 ms
* **corrupt_sample.pdf:** `[EXPECTED/FAIL]` — 77.7 ms (`Failed to open file ... as type pdf.`)

### Disclosure

This project was developed with AI-assisted coding guidance for scaffolding boilerplate modules, Pydantic schemas, UI components, and automated test cases. All code was locally executed, tested (`python -m pytest -v`), and evaluated on real files.
