import json
from typing import Any, Dict, List

from app.database import get_conn

AMOUNT_TOLERANCE = 0.05


def validate_invoice(
    document_id: int,
    extracted: Dict[str, Any],
    file_type: str = "pdf",
) -> List[Dict[str, str]]:
    """Run Task 3 validation rules on a single extracted document."""
    errors: List[Dict[str, str]] = []

    if file_type in ("spreadsheet", "xlsx", "xls", "csv") and not extracted.get("invoice_number"):
        return errors

    required_fields = ["invoice_number", "invoice_date", "supplier_name", "total", "currency"]
    for field in required_fields:
        val = extracted.get(field)
        if val is None or (isinstance(val, str) and not val.strip()):
            errors.append(
                {
                    "rule_code": "MISSING_FIELD",
                    "severity": "error",
                    "message": f"Required field '{field}' is missing or uncertain.",
                }
            )

    subtotal = extracted.get("subtotal")
    tax = extracted.get("tax")
    total = extracted.get("total")
    line_items = extracted.get("line_items") or []

    for label, val in [("subtotal", subtotal), ("tax", tax), ("total", total)]:
        if val is not None:
            try:
                num = float(val)
                if num < 0:
                    errors.append(
                        {
                            "rule_code": "NEGATIVE_AMOUNT",
                            "severity": "error",
                            "message": f"Field '{label}' cannot be negative ({num}).",
                        }
                    )
            except (TypeError, ValueError):
                errors.append(
                    {
                        "rule_code": "INVALID_NUMBER",
                        "severity": "error",
                        "message": f"Field '{label}' is not a valid number ({val}).",
                    }
                )

    if subtotal is not None and tax is not None and total is not None:
        try:
            expected_total = float(subtotal) + float(tax)
            actual_total = float(total)
            if abs(expected_total - actual_total) > AMOUNT_TOLERANCE:
                errors.append(
                    {
                        "rule_code": "TOTAL_MISMATCH",
                        "severity": "error",
                        "message": (
                            f"Subtotal ({subtotal}) + Tax ({tax}) = {expected_total:.2f}, "
                            f"which does not match Total ({actual_total:.2f})."
                        ),
                    }
                )
        except (TypeError, ValueError):
            pass

    item_amounts = []
    for item in line_items:
        amt = item.get("amount")
        if amt is not None:
            try:
                item_amounts.append(float(amt))
            except (TypeError, ValueError):
                continue

    if item_amounts:
        items_sum = sum(item_amounts)
        if subtotal is not None:
            if abs(items_sum - float(subtotal)) > AMOUNT_TOLERANCE:
                errors.append(
                    {
                        "rule_code": "LINE_ITEMS_SUBTOTAL_MISMATCH",
                        "severity": "warning",
                        "message": (
                            f"Sum of line items ({items_sum:.2f}) does not match "
                            f"Subtotal ({float(subtotal):.2f})."
                        ),
                    }
                )
        elif total is not None and tax is None:
            if abs(items_sum - float(total)) > AMOUNT_TOLERANCE:
                errors.append(
                    {
                        "rule_code": "LINE_ITEMS_TOTAL_MISMATCH",
                        "severity": "warning",
                        "message": (
                            f"Sum of line items ({items_sum:.2f}) does not match "
                            f"Total ({float(total):.2f})."
                        ),
                    }
                )

    inv_no = (extracted.get("invoice_number") or "").strip()
    supplier = (extracted.get("supplier_name") or "").strip()
    if inv_no:
        conn = get_conn()
        try:
            dups = conn.execute(
                """
                SELECT id, filename FROM documents
                WHERE id != ?
                  AND LOWER(COALESCE(invoice_number, '')) = LOWER(?)
                  AND LOWER(COALESCE(supplier_name, '')) = LOWER(?)
                """,
                (document_id, inv_no, supplier),
            ).fetchall()
            if dups:
                names = ", ".join(f"#{d['id']} ({d['filename']})" for d in dups)
                errors.append(
                    {
                        "rule_code": "DUPLICATE_INVOICE",
                        "severity": "error",
                        "message": f"Duplicate invoice '{inv_no}' from '{supplier}' matches: {names}.",
                    }
                )
        finally:
            conn.close()

    return errors


def run_cross_verification() -> Dict[str, Any]:
    """Perform PDF-PDF duplicate/conflict check and PDF-Excel/CSV cross-verification."""
    conn = get_conn()
    try:
        docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE status = 'completed'").fetchall()]
    finally:
        conn.close()

    invoices = [
        d for d in docs
        if d["file_type"] in ("pdf", "image", "jpg", "jpeg", "png", "tiff", "tif")
        and d.get("invoice_number")
    ]
    spreadsheets = [
        d for d in docs
        if d["file_type"] in ("spreadsheet", "xlsx", "xls", "csv")
        and d.get("spreadsheet_rows_json")
    ]

    pdf_conflicts: List[Dict[str, Any]] = []
    seen_map: Dict[str, List[Dict[str, Any]]] = {}
    for inv in invoices:
        key = inv["invoice_number"].strip().lower()
        seen_map.setdefault(key, []).append(inv)

    for _, group in seen_map.items():
        if len(group) > 1:
            totals = {round(float(g["total"]), 2) for g in group if g.get("total") is not None}
            pdf_conflicts.append(
                {
                    "invoice_number": group[0]["invoice_number"],
                    "documents": [{"id": g["id"], "filename": g["filename"], "total": g["total"]} for g in group],
                    "issue": "AMOUNT_CONFLICT" if len(totals) > 1 else "DUPLICATE_INVOICE",
                }
            )

    excel_matches: List[Dict[str, Any]] = []
    excel_mismatches: List[Dict[str, Any]] = []
    missing_in_excel: List[Dict[str, Any]] = []

    ledger_index: Dict[str, List[Dict[str, Any]]] = {}
    for sheet_doc in spreadsheets:
        rows = json.loads(sheet_doc["spreadsheet_rows_json"])
        for row in rows:
            lower_row = {str(k).strip().lower(): v for k, v in row.items()}
            inv_val = (
                lower_row.get("invoice_number")
                or lower_row.get("invoice no")
                or lower_row.get("invoice_id")
                or lower_row.get("invoice")
            )
            if inv_val is not None and str(inv_val).strip():
                ledger_index.setdefault(str(inv_val).strip().lower(), []).append(
                    {"sheet_doc_id": sheet_doc["id"], "filename": sheet_doc["filename"], "row": lower_row}
                )

    for inv in invoices:
        key = inv["invoice_number"].strip().lower()
        if key not in ledger_index:
            missing_in_excel.append(
                {"id": inv["id"], "filename": inv["filename"], "invoice_number": inv["invoice_number"], "total": inv["total"]}
            )
            continue
        matched_entry = ledger_index[key][0]
        row = matched_entry["row"]
        sheet_total = row.get("total") or row.get("amount") or row.get("grand_total")
        try:
            sheet_total_num = float(sheet_total) if sheet_total not in (None, "") else None
        except ValueError:
            sheet_total_num = None

        if inv.get("total") is not None and sheet_total_num is not None:
            if abs(float(inv["total"]) - sheet_total_num) <= AMOUNT_TOLERANCE:
                excel_matches.append(
                    {
                        "invoice_number": inv["invoice_number"],
                        "pdf_total": inv["total"],
                        "sheet_total": sheet_total_num,
                        "sheet_file": matched_entry["filename"],
                    }
                )
            else:
                excel_mismatches.append(
                    {
                        "invoice_number": inv["invoice_number"],
                        "pdf_total": inv["total"],
                        "sheet_total": sheet_total_num,
                        "sheet_file": matched_entry["filename"],
                    }
                )

    return {
        "total_invoices_checked": len(invoices),
        "total_spreadsheets_checked": len(spreadsheets),
        "pdf_pdf_conflicts": pdf_conflicts,
        "pdf_excel_matches": excel_matches,
        "pdf_excel_mismatches": excel_mismatches,
        "invoices_missing_in_excel": missing_in_excel,
    }
