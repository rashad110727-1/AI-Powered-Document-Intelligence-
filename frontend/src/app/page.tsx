"use client";

import { useEffect, useState, FormEvent } from "react";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface DocSummary {
  id: number;
  filename: string;
  file_type: string;
  page_count: number;
  status: string;
  invoice_number?: string | null;
  invoice_date?: string | null;
  supplier_name?: string | null;
  customer_name?: string | null;
  subtotal?: number | null;
  tax?: number | null;
  total?: number | null;
  currency?: string | null;
  needs_review: number | boolean;
  processing_time_ms: number;
  error_message?: string | null;
  similarity_score?: number;
}

interface DocDetail extends DocSummary {
  raw_text?: string;
  extracted?: Record<string, any> | null;
  validation_errors?: { id: number; rule_code: string; severity: string; message: string }[];
  history?: { id: number; event_type: string; details: string; created_at: string }[];
}

export default function HomePage() {
  const [docs, setDocs] = useState<DocSummary[]>([]);
  const [stats, setStats] = useState({ total: 0, completed: 0, failed: 0, needs_review: 0 });
  const [files, setFiles] = useState<FileList | null>(null);
  const [uploading, setUploading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"keyword" | "semantic">("semantic");
  const [selectedDoc, setSelectedDoc] = useState<DocDetail | null>(null);
  const [editForm, setEditForm] = useState<Record<string, string>>({});
  const [crossReport, setCrossReport] = useState<any | null>(null);
  const [message, setMessage] = useState<string>("");

  async function fetchDocs() {
    try {
      const res = await fetch(`${API_BASE}/api/documents`);
      const data = await res.json();
      setDocs(data.documents || []);
      const sRes = await fetch(`${API_BASE}/api/stats`);
      setStats(await sRes.json());
    } catch {
      setMessage("Backend চালু আছে কি না চেক করুন (http://localhost:8000)");
    }
  }

  useEffect(() => {
    fetchDocs();
    const id = setInterval(() => {
      if (!searchQuery.trim()) fetchDocs();
    }, 3000);
    return () => clearInterval(id);
  }, [searchQuery]);

  async function handleUpload(e: FormEvent) {
    e.preventDefault();
    if (!files || files.length === 0) return;
    setUploading(true);
    setMessage("");
    const formData = new FormData();
    Array.from(files).forEach((f) => formData.append("files", f));
    try {
      const res = await fetch(`${API_BASE}/api/documents/upload`, {
        method: "POST",
        body: formData,
      });
      const data = await res.json();
      setMessage(`${data.uploaded?.length || 0} টি ফাইল আপলোড হয়েছে; ব্যাকগ্রাউন্ডে প্রসেস হচ্ছে।`);
      setFiles(null);
      await fetchDocs();
    } catch {
      setMessage("আপলোড ব্যর্থ হয়েছে।");
    } finally {
      setUploading(false);
    }
  }

  async function handleSearch(e: FormEvent) {
    e.preventDefault();
    if (!searchQuery.trim()) {
      await fetchDocs();
      return;
    }
    const res = await fetch(
      `${API_BASE}/api/documents/search?q=${encodeURIComponent(searchQuery)}&mode=${searchMode}`
    );
    const data = await res.json();
    setDocs(data.results || []);
  }

  async function openDetail(id: number) {
    const res = await fetch(`${API_BASE}/api/documents/${id}`);
    const data: DocDetail = await res.json();
    setSelectedDoc(data);
    setEditForm({
      invoice_number: data.invoice_number ?? "",
      invoice_date: data.invoice_date ?? "",
      supplier_name: data.supplier_name ?? "",
      customer_name: data.customer_name ?? "",
      currency: data.currency ?? "",
      subtotal: data.subtotal != null ? String(data.subtotal) : "",
      tax: data.tax != null ? String(data.tax) : "",
      total: data.total != null ? String(data.total) : "",
    });
  }

  async function saveCorrection(e: FormEvent) {
    e.preventDefault();
    if (!selectedDoc) return;
    const payload = {
      invoice_number: editForm.invoice_number || null,
      invoice_date: editForm.invoice_date || null,
      supplier_name: editForm.supplier_name || null,
      customer_name: editForm.customer_name || null,
      currency: editForm.currency || null,
      subtotal: editForm.subtotal !== "" ? Number(editForm.subtotal) : null,
      tax: editForm.tax !== "" ? Number(editForm.tax) : null,
      total: editForm.total !== "" ? Number(editForm.total) : null,
    };
    const res = await fetch(`${API_BASE}/api/documents/${selectedDoc.id}/correct`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const updated = await res.json();
    setSelectedDoc(updated);
    setMessage("সংশোধন সেভ ও পুনরায় ভ্যালিডেট করা হয়েছে।");
    fetchDocs();
  }

  async function handleReprocess(id: number) {
    await fetch(`${API_BASE}/api/documents/${id}/reprocess`, { method: "POST" });
    setMessage(`ডকুমেন্ট #${id} পুনরায় প্রসেসিংয়ে পাঠানো হয়েছে।`);
    fetchDocs();
  }

  async function handleCrossVerify() {
    const res = await fetch(`${API_BASE}/api/cross-verify`, { method: "POST" });
    setCrossReport(await res.json());
  }

  return (
    <main className="min-h-screen bg-slate-50 text-slate-900 p-6 max-w-7xl mx-auto">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold">AI Document Intelligence Dashboard</h1>
          <p className="text-sm text-slate-600">
            PDF, Image OCR, Excel ও CSV প্রসেসিং, AI Extraction, Validation এবং Search
          </p>
        </div>
        <button
          onClick={handleCrossVerify}
          className="px-4 py-2 rounded-lg bg-indigo-600 text-white text-sm font-medium hover:bg-indigo-700"
        >
          Run Cross-Verification (PDF–PDF & PDF–Excel)
        </button>
      </header>

      <section className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        {[
          { label: "Total Docs", val: stats.total },
          { label: "Completed", val: stats.completed },
          { label: "Needs Review", val: stats.needs_review },
          { label: "Failed", val: stats.failed },
        ].map((card) => (
          <div key={card.label} className="bg-white rounded-xl p-4 shadow-sm border border-slate-200">
            <div className="text-xs text-slate-500">{card.label}</div>
            <div className="text-2xl font-bold mt-1">{card.val}</div>
          </div>
        ))}
      </section>

      <section className="bg-white rounded-xl p-4 shadow-sm border border-slate-200 mb-6">
        <form onSubmit={handleUpload} className="flex flex-wrap items-center gap-3">
          <input
            type="file"
            multiple
            accept=".pdf,.jpg,.jpeg,.png,.tiff,.tif,.xlsx,.xls,.csv"
            onChange={(e) => setFiles(e.target.files)}
            className="text-sm file:mr-3 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-slate-900 file:text-white"
          />
          <button
            type="submit"
            disabled={uploading || !files}
            className="px-4 py-2 rounded-lg bg-blue-600 text-white text-sm font-medium disabled:opacity-50"
          >
            {uploading ? "Uploading..." : "Upload & Process"}
          </button>
          {message && <span className="text-sm text-emerald-700">{message}</span>}
        </form>
      </section>

      <section className="bg-white rounded-xl p-4 shadow-sm border border-slate-200 mb-6">
        <form onSubmit={handleSearch} className="flex flex-wrap gap-3">
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="ইনভয়েস নম্বর, সাপ্লায়ার বা যেকোনো শব্দ লিখুন..."
            className="flex-1 min-w-[240px] border border-slate-300 rounded-lg px-3 py-2 text-sm"
          />
          <select
            value={searchMode}
            onChange={(e) => setSearchMode(e.target.value as "keyword" | "semantic")}
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          >
            <option value="semantic">Semantic Search</option>
            <option value="keyword">Keyword Search</option>
          </select>
          <button type="submit" className="px-4 py-2 rounded-lg bg-slate-900 text-white text-sm">
            Search
          </button>
          {searchQuery && (
            <button
              type="button"
              onClick={() => {
                setSearchQuery("");
                fetchDocs();
              }}
              className="px-3 py-2 rounded-lg border text-sm"
            >
              Clear
            </button>
          )}
        </form>
      </section>

      {crossReport && (
        <section className="bg-indigo-50 border border-indigo-200 rounded-xl p-4 mb-6 text-sm">
          <div className="flex justify-between items-center mb-2">
            <h2 className="font-semibold">Cross-Verification Summary</h2>
            <button onClick={() => setCrossReport(null)} className="text-xs underline">
              Close
            </button>
          </div>
          <p>
            PDF–PDF Conflicts: <strong>{crossReport.pdf_pdf_conflicts?.length || 0}</strong> | PDF–Excel Matches:{" "}
            <strong>{crossReport.pdf_excel_matches?.length || 0}</strong> | Mismatches:{" "}
            <strong>{crossReport.pdf_excel_mismatches?.length || 0}</strong> | Missing in Excel:{" "}
            <strong>{crossReport.invoices_missing_in_excel?.length || 0}</strong>
          </p>
        </section>
      )}

      <section className="bg-white rounded-xl shadow-sm border border-slate-200 overflow-x-auto">
        <table className="w-full text-sm text-left">
          <thead className="bg-slate-100 text-slate-600 text-xs uppercase">
            <tr>
              <th className="p-3">ID</th>
              <th className="p-3">File</th>
              <th className="p-3">Status</th>
              <th className="p-3">Invoice #</th>
              <th className="p-3">Supplier</th>
              <th className="p-3">Total</th>
              <th className="p-3">Review</th>
              <th className="p-3">Actions</th>
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id} className="border-t border-slate-100 hover:bg-slate-50">
                <td className="p-3">#{d.id}</td>
                <td className="p-3 font-medium">
                  {d.filename}
                  {d.similarity_score != null && (
                    <span className="ml-2 text-xs text-indigo-600">({d.similarity_score})</span>
                  )}
                </td>
                <td className="p-3">
                  <span
                    className={`px-2 py-0.5 rounded-full text-xs ${
                      d.status === "completed"
                        ? "bg-emerald-100 text-emerald-700"
                        : d.status === "failed"
                        ? "bg-rose-100 text-rose-700"
                        : "bg-amber-100 text-amber-700"
                    }`}
                  >
                    {d.status}
                  </span>
                </td>
                <td className="p-3">{d.invoice_number || "—"}</td>
                <td className="p-3">{d.supplier_name || "—"}</td>
                <td className="p-3">{d.total != null ? `${d.currency || ""} ${d.total}` : "—"}</td>
                <td className="p-3">
                  {d.needs_review ? (
                    <span className="text-xs px-2 py-0.5 rounded-full bg-amber-100 text-amber-800">Needs Review</span>
                  ) : (
                    <span className="text-xs text-emerald-700">OK</span>
                  )}
                </td>
                <td className="p-3 flex gap-2">
                  <button onClick={() => openDetail(d.id)} className="text-blue-600 hover:underline text-xs">
                    Inspect / Edit
                  </button>
                  <button onClick={() => handleReprocess(d.id)} className="text-slate-600 hover:underline text-xs">
                    Reprocess
                  </button>
                </td>
              </tr>
            ))}
            {docs.length === 0 && (
              <tr>
                <td colSpan={8} className="p-6 text-center text-slate-500">
                  এখনো কোনো ডকুমেন্ট আপলোড করা হয়নি।
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>

      {selectedDoc && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl max-w-3xl w-full max-h-[90vh] overflow-y-auto p-6">
            <div className="flex justify-between items-center mb-4">
              <h2 className="text-lg font-bold">
                #{selectedDoc.id} — {selectedDoc.filename}
              </h2>
              <button onClick={() => setSelectedDoc(null)} className="text-slate-500 hover:text-slate-900">
                ✕
              </button>
            </div>

            {selectedDoc.validation_errors && selectedDoc.validation_errors.length > 0 && (
              <div className="mb-4 bg-amber-50 border border-amber-200 rounded-lg p-3">
                <h3 className="text-xs font-bold uppercase text-amber-800 mb-1">Validation Flags</h3>
                <ul className="text-xs space-y-1 text-amber-900 list-disc pl-4">
                  {selectedDoc.validation_errors.map((err) => (
                    <li key={err.id}>
                      <strong>[{err.rule_code}]</strong> {err.message}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <form onSubmit={saveCorrection} className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-6">
              {Object.keys(editForm).map((key) => (
                <label key={key} className="text-xs font-medium text-slate-700">
                  {key}
                  <input
                    type="text"
                    value={editForm[key]}
                    onChange={(e) => setEditForm({ ...editForm, [key]: e.target.value })}
                    className="mt-1 w-full border border-slate-300 rounded-lg px-2 py-1.5 text-sm"
                  />
                </label>
              ))}
              <div className="md:col-span-2 flex justify-end gap-2 mt-2">
                <button type="submit" className="px-4 py-2 bg-emerald-600 text-white rounded-lg text-sm">
                  Save Correction & Re-Validate
                </button>
              </div>
            </form>

            {(selectedDoc.extracted?.line_items?.length ?? 0) > 0 && (
              <div className="mb-4">
                <h3 className="text-xs font-bold uppercase text-slate-500 mb-2">Line Items</h3>
                <table className="w-full text-xs border border-slate-200">
                  <thead className="bg-slate-100">
                    <tr>
                      <th className="p-2 text-left">Description</th>
                      <th className="p-2">Qty</th>
                      <th className="p-2">Unit Price</th>
                      <th className="p-2">Amount</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedDoc.extracted?.line_items?.map((item: any, idx: number) => (
                      <tr key={idx} className="border-t border-slate-100">
                        <td className="p-2">{item.description || "—"}</td>
                        <td className="p-2 text-center">{item.quantity ?? "—"}</td>
                        <td className="p-2 text-center">{item.unit_price ?? "—"}</td>
                        <td className="p-2 text-center">{item.amount ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <details className="text-xs">
              <summary className="cursor-pointer font-semibold text-slate-600">Raw Extracted Text</summary>
              <pre className="mt-2 bg-slate-100 p-3 rounded-lg whitespace-pre-wrap max-h-48 overflow-y-auto">
                {selectedDoc.raw_text || "No text extracted."}
              </pre>
            </details>
          </div>
        </div>
      )}
    </main>
  );
}
