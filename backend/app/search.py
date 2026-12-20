import json
from typing import Any, Dict, List, Optional

import numpy as np

from app.database import get_conn
from app.extractor import generate_embedding


def keyword_search(
    q: Optional[str] = None,
    status: Optional[str] = None,
    needs_review: Optional[bool] = None,
    min_total: Optional[float] = None,
    max_total: Optional[float] = None,
) -> List[Dict[str, Any]]:
    clauses = ["1=1"]
    params: List[Any] = []

    if q and q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(filename LIKE ? OR COALESCE(invoice_number,'') LIKE ? OR COALESCE(supplier_name,'') LIKE ? "
            "OR COALESCE(customer_name,'') LIKE ? OR COALESCE(raw_text,'') LIKE ?)"
        )
        params.extend([like, like, like, like, like])
    if status:
        clauses.append("status = ?")
        params.append(status)
    if needs_review is not None:
        clauses.append("needs_review = ?")
        params.append(1 if needs_review else 0)
    if min_total is not None:
        clauses.append("total >= ?")
        params.append(min_total)
    if max_total is not None:
        clauses.append("total <= ?")
        params.append(max_total)

    sql = f"""
        SELECT id, filename, file_type, page_count, status, invoice_number, invoice_date,
               supplier_name, customer_name, subtotal, tax, total, currency,
               needs_review, processing_time_ms, error_message, created_at, updated_at
        FROM documents
        WHERE {' AND '.join(clauses)}
        ORDER BY id DESC
    """
    conn = get_conn()
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def semantic_search(query: str, top_k: int = 10) -> List[Dict[str, Any]]:
    if not query or not query.strip():
        return keyword_search()

    q_vec_list, q_model = generate_embedding(query)
    q_vec = np.array(q_vec_list, dtype=np.float32)
    q_norm = np.linalg.norm(q_vec)
    if q_norm == 0:
        return keyword_search(q=query)
    q_vec = q_vec / q_norm

    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT d.id, d.filename, d.file_type, d.page_count, d.status, d.invoice_number,
                   d.invoice_date, d.supplier_name, d.customer_name, d.subtotal, d.tax, d.total,
                   d.currency, d.needs_review, d.processing_time_ms, d.error_message,
                   d.created_at, d.updated_at, e.vector_json, e.model_name
            FROM documents d
            JOIN embeddings e ON e.document_id = d.id
            """
        ).fetchall()
    finally:
        conn.close()

    scored: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        model_name = item.pop("model_name")
        vec_json = item.pop("vector_json")
        if model_name != q_model:
            continue
        doc_vec = np.array(json.loads(vec_json), dtype=np.float32)
        denom = np.linalg.norm(doc_vec)
        score = float(np.dot(q_vec, doc_vec / denom)) if denom > 0 and doc_vec.shape == q_vec.shape else 0.0
        item["similarity_score"] = round(score, 4)
        scored.append(item)

    if not scored:
        return keyword_search(q=query)

    scored.sort(key=lambda x: x["similarity_score"], reverse=True)
    return scored[:top_k]
