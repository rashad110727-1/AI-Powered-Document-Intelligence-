import time
from pathlib import Path

import pymupdf
from dotenv import load_dotenv

load_dotenv()

from app.extractor import extract_invoice_data
from app.processor import process_document

LABELED_SAMPLES = [
    {
        "filename": "inv_001.pdf",
        "text": (
            "INVOICE\nInvoice Number: INV-1001\nInvoice Date: 2026-11-15\n"
            "Supplier: Alpha Tech Ltd\nCustomer: Beta Corp\nCurrency: USD\n"
            "Item: Cloud Hosting | Qty: 1 | Price: 500.00 | Amount: 500.00\n"
            "Subtotal: 500.00\nTax: 50.00\nTotal: 550.00\n"
        ),
        "expected": {
            "invoice_number": "INV-1001",
            "supplier_name": "Alpha Tech Ltd",
            "currency": "USD",
            "subtotal": 500.0,
            "tax": 50.0,
            "total": 550.0,
        },
    },
    {
        "filename": "inv_002.pdf",
        "text": (
            "TAX INVOICE\nInvoice No: INV-1002\nDate: 2026-11-20\n"
            "From: Delta Logistics\nBill To: Gamma Retail\nCurrency: USD\n"
            "Item: Freight Delivery | Qty: 2 | Price: 150.00 | Amount: 300.00\n"
            "Subtotal: 300.00\nTax: 30.00\nTotal: 330.00\n"
        ),
        "expected": {
            "invoice_number": "INV-1002",
            "supplier_name": "Delta Logistics",
            "currency": "USD",
            "subtotal": 300.0,
            "tax": 30.0,
            "total": 330.0,
        },
    },
]


def build_pdf(path: Path, text: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()


def main() -> None:
    out_dir = Path("eval_dataset")
    out_dir.mkdir(exist_ok=True)

    test_files = []
    for sample in LABELED_SAMPLES:
        p = out_dir / sample["filename"]
        build_pdf(p, sample["text"])
        test_files.append((p, sample["expected"]))

    corrupt = out_dir / "corrupt_sample.pdf"
    corrupt.write_bytes(b"INVALID_PDF_DATA")
    test_files.append((corrupt, None))

    total_docs = len(test_files)
    success = 0
    failed = 0
    field_hits = 0
    field_total = 0
    times_ms = []

    for path, expected in test_files:
        t0 = time.perf_counter()
        try:
            parsed = process_document(str(path))
            extracted = extract_invoice_data(parsed["raw_text"]).model_dump()
            elapsed = (time.perf_counter() - t0) * 1000
            times_ms.append(elapsed)
            success += 1
            if expected:
                for k, exp_val in expected.items():
                    field_total += 1
                    got = extracted.get(k)
                    if isinstance(exp_val, float) and got is not None:
                        if abs(float(got) - exp_val) < 0.01:
                            field_hits += 1
                    elif str(got).strip().lower() == str(exp_val).strip().lower():
                        field_hits += 1
            print(f"[OK] {path.name} — {elapsed:.1f} ms")
        except Exception as exc:
            elapsed = (time.perf_counter() - t0) * 1000
            failed += 1
            print(f"[EXPECTED/FAIL] {path.name} — {elapsed:.1f} ms — {exc}")

    accuracy = (field_hits / field_total * 100) if field_total else 0.0
    avg_time = (sum(times_ms) / len(times_ms)) if times_ms else 0.0
    print("\n=== EVALUATION SUMMARY (ACTUAL MEASURED) ===")
    print(f"Total Documents: {total_docs}")
    print(f"Success Rate: {success}/{total_docs} ({success / total_docs * 100:.1f}%)")
    print(f"Failure Rate: {failed}/{total_docs} ({failed / total_docs * 100:.1f}%)")
    print(f"Field Extraction Accuracy: {field_hits}/{field_total} ({accuracy:.1f}%)")
    print(f"Avg Processing Time (successful docs): {avg_time:.1f} ms")


if __name__ == "__main__":
    main()
