import gc
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np
import pandas as pd
import pymupdf
import pytesseract
from PIL import Image

SUPPORTED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".xlsx", ".xls", ".csv"}

tesseract_cmd = os.getenv("TESSERACT_CMD", "").strip()
if tesseract_cmd:
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd


def _preprocess_image_for_ocr(img_bgr: np.ndarray) -> np.ndarray:
    """Enhance poor-quality scans/photos before OCR."""
    if len(img_bgr.shape) == 3:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    else:
        gray = img_bgr

    h, w = gray.shape[:2]
    if max(h, w) < 1200:
        gray = cv2.resize(gray, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)

    denoised = cv2.bilateralFilter(gray, 7, 50, 50)
    thresh = cv2.adaptiveThreshold(
        denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
    )
    return thresh


def _ocr_numpy_image(img_bgr: np.ndarray) -> str:
    processed = _preprocess_image_for_ocr(img_bgr)
    text = pytesseract.image_to_string(processed, config="--oem 3 --psm 6")
    return text.strip()


def process_image(file_path: str) -> Dict[str, Any]:
    try:
        with Image.open(file_path) as pil_img:
            pil_img.verify()
        img = cv2.imread(file_path)
        if img is None:
            raise ValueError("Corrupted or unreadable image file.")
        text = _ocr_numpy_image(img)
        return {
            "file_type": "image",
            "page_count": 1,
            "raw_text": text,
            "spreadsheet_rows": [],
            "triage_summary": {"OCR_NEEDED": 1},
        }
    except Exception as exc:
        raise ValueError(f"Image processing failed: {exc}") from exc


def _classify_pdf_page(page: pymupdf.Page) -> Tuple[str, str]:
    """Lightweight page triage before running expensive OCR."""
    text = page.get_text("text") or ""
    char_count = len(text.strip())
    page_area = max(page.rect.width * page.rect.height, 1.0)

    img_area = 0.0
    for info in page.get_image_info():
        bbox = info.get("bbox")
        if bbox:
            w = max(0.0, bbox[2] - bbox[0])
            h = max(0.0, bbox[3] - bbox[1])
            img_area += w * h
    coverage = img_area / page_area

    if char_count < 20 and coverage < 0.02:
        return "SKIP", ""
    if char_count < 30 and coverage > 0.25:
        return "OCR_NEEDED", ""
    return "TEXT_ONLY", text.strip()


def process_pdf(file_path: str, max_pages: int = 1000, ocr_dpi: int = 200) -> Dict[str, Any]:
    """Memory-safe PDF extraction designed for multi-page and ~1000-page PDFs."""
    doc = None
    chunks: List[str] = []
    triage_counts = {"SKIP": 0, "TEXT_ONLY": 0, "OCR_NEEDED": 0}
    mat = pymupdf.Matrix(ocr_dpi / 72, ocr_dpi / 72)

    try:
        doc = pymupdf.open(file_path)
        total_pages = len(doc)
        if total_pages == 0:
            raise ValueError("PDF has zero pages.")

        pages_to_process = min(total_pages, max_pages)
        for idx in range(pages_to_process):
            page = doc[idx]
            bucket, native_text = _classify_pdf_page(page)
            triage_counts[bucket] += 1

            if bucket == "TEXT_ONLY":
                chunks.append(f"\n--- PAGE {idx + 1} ---\n{native_text}")
            elif bucket == "OCR_NEEDED":
                pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csGRAY, alpha=False)
                img_np = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
                ocr_text = _ocr_numpy_image(img_np)
                if ocr_text:
                    chunks.append(f"\n--- PAGE {idx + 1} (OCR) ---\n{ocr_text}")
                del pix, img_np

            if (idx + 1) % 25 == 0:
                pymupdf.TOOLS.store_shrink(100)
                gc.collect()

        return {
            "file_type": "pdf",
            "page_count": total_pages,
            "raw_text": "\n".join(chunks).strip(),
            "spreadsheet_rows": [],
            "triage_summary": triage_counts,
        }
    except Exception as exc:
        raise ValueError(f"PDF processing failed: {exc}") from exc
    finally:
        if doc is not None:
            doc.close()
        pymupdf.TOOLS.store_shrink(100)
        gc.collect()


def process_spreadsheet(file_path: str) -> Dict[str, Any]:
    """Parse multi-sheet XLSX/XLS or CSV into structured records + text."""
    ext = Path(file_path).suffix.lower()
    all_rows: List[Dict[str, Any]] = []
    text_parts: List[str] = []

    try:
        if ext == ".csv":
            df = pd.read_csv(file_path).fillna("")
            records = df.to_dict(orient="records")
            for r in records:
                r["_sheet"] = "CSV"
            all_rows.extend(records)
            text_parts.append("--- SHEET: CSV ---\n" + df.to_csv(index=False))
            sheet_count = 1
        else:
            sheets = pd.read_excel(file_path, sheet_name=None)
            sheet_count = len(sheets)
            for sheet_name, df in sheets.items():
                df = df.fillna("")
                records = df.to_dict(orient="records")
                for r in records:
                    r["_sheet"] = str(sheet_name)
                all_rows.extend(records)
                text_parts.append(f"--- SHEET: {sheet_name} ---\n" + df.to_csv(index=False))

        clean_rows: List[Dict[str, Any]] = []
        for row in all_rows:
            clean_row = {}
            for k, v in row.items():
                if isinstance(v, (pd.Timestamp,)):
                    clean_row[str(k)] = v.strftime("%Y-%m-%d")
                elif isinstance(v, (np.integer, np.floating)):
                    clean_row[str(k)] = float(v)
                else:
                    clean_row[str(k)] = v
            clean_rows.append(clean_row)

        return {
            "file_type": "spreadsheet",
            "page_count": sheet_count,
            "raw_text": "\n\n".join(text_parts).strip(),
            "spreadsheet_rows": clean_rows,
            "triage_summary": {"SHEETS": sheet_count, "ROWS": len(clean_rows)},
        }
    except Exception as exc:
        raise ValueError(f"Spreadsheet processing failed: {exc}") from exc


def process_document(file_path: str) -> Dict[str, Any]:
    ext = Path(file_path).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file format: {ext}")
    if ext == ".pdf":
        return process_pdf(file_path)
    if ext in {".jpg", ".jpeg", ".png", ".tiff", ".tif"}:
        return process_image(file_path)
    return process_spreadsheet(file_path)
