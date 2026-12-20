import json
import os
import re
import time
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# Load backend/.env reliably regardless of working directory
_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=_ENV_PATH, override=True)


class LineItem(BaseModel):
    description: Optional[str] = Field(default=None, description="Item or service description.")
    quantity: Optional[float] = Field(default=None, description="Quantity if explicitly stated.")
    unit_price: Optional[float] = Field(default=None, description="Price per unit if explicitly stated.")
    amount: Optional[float] = Field(default=None, description="Line total amount if explicitly stated.")


class InvoiceExtraction(BaseModel):
    invoice_number: Optional[str] = Field(default=None, description="Invoice ID/number, or null if absent.")
    invoice_date: Optional[str] = Field(default=None, description="Invoice date (YYYY-MM-DD if clear), or null.")
    supplier_name: Optional[str] = Field(default=None, description="Vendor/seller company name, or null.")
    customer_name: Optional[str] = Field(default=None, description="Buyer/bill-to name, or null.")
    currency: Optional[str] = Field(default=None, description="ISO currency code like USD, EUR, BDT, or null.")
    subtotal: Optional[float] = Field(default=None, description="Subtotal before tax, or null.")
    tax: Optional[float] = Field(default=None, description="Tax/VAT amount, or null.")
    total: Optional[float] = Field(default=None, description="Grand total amount, or null.")
    line_items: List[LineItem] = Field(default_factory=list, description="Extracted line items.")
    uncertainty_notes: Optional[str] = Field(
        default=None, description="Brief note on any unclear or missing fields."
    )


SYSTEM_INSTRUCTION = """You are a strict financial document extraction engine.
Extract invoice details ONLY from the provided document text.
CRITICAL RULES:
- Never guess, fabricate, or calculate missing values.
- If any field is absent, illegible, or uncertain, return null for that field.
- Preserve numbers accurately without currency symbols.
- Keep uncertainty_notes short and factual when fields are missing or ambiguous.
"""


def _get_client() -> genai.Client:
    load_dotenv(dotenv_path=_ENV_PATH, override=True)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set in backend/.env")
    return genai.Client(api_key=api_key)


def extract_invoice_data(raw_text: str, max_retries: int = 3) -> InvoiceExtraction:
    if not raw_text or len(raw_text.strip()) < 5:
        return InvoiceExtraction(uncertainty_notes="No readable text extracted from document.")

    clipped_text = raw_text[:40000]
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    client = _get_client()

    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=InvoiceExtraction,
        temperature=0.0,
    )

    last_error = None
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=f"Extract structured invoice data from this text:\n\n{clipped_text}",
                config=config,
            )
            if hasattr(response, "parsed") and isinstance(response.parsed, InvoiceExtraction):
                return response.parsed
            if response.text:
                data = json.loads(response.text)
                return InvoiceExtraction.model_validate(data)
            raise ValueError("Empty response from Gemini API.")
        except Exception as exc:
            last_error = exc
            err_msg = str(exc).lower()
            if any(code in err_msg for code in ("429", "503", "resource_exhausted", "unavailable", "overloaded")):
                time.sleep(2 ** (attempt + 1))
                continue
            raise

    raise RuntimeError(f"AI extraction failed after {max_retries} retries: {last_error}")


def generate_embedding(text: str) -> tuple[List[float], str]:
    """Generate text embedding using Gemini API, with safe local fallback."""
    clipped = (text or "")[:8000]
    embed_model = os.getenv("EMBEDDING_MODEL", "text-embedding-004").strip()
    try:
        client = _get_client()
        res = client.models.embed_content(model=embed_model, contents=clipped)
        if res.embeddings and res.embeddings[0].values:
            return list(res.embeddings[0].values), embed_model
    except Exception:
        pass

    vec = [0.0] * 64
    tokens = re.findall(r"[a-z0-9]+", clipped.lower())
    for tok in tokens:
        idx = hash(tok) % 64
        vec[idx] += 1.0
    norm = sum(x * x for x in vec) ** 0.5
    if norm > 0:
        vec = [x / norm for x in vec]
    return vec, "local-hash-fallback"