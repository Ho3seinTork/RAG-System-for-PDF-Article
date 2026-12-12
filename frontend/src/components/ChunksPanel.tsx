import { useMemo, useState } from "react";
import { post } from "../lib/api";
import { t } from "../lib/i18n";
import type { Chunk, Provider, TraceStep } from "../lib/types";
import { ScoreChips, TracePanel } from "./AnswerView";

type Props = {
  docId: number;
  chunks: Chunk[];
  providers: Provider[];
  settings: any;
  onPick: (c: Chunk) => void;
};

export default function ChunksPanel({ docId, chunks, providers, settings, onPick }: Props) {
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const [engine, setEngine] = useState("hybrid");
  const [result, setResult] = useState<{ trace: TraceStep[]; chunks: Chunk[]; note: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [ctxProvider, setCtxProvider] = useState(settings?.chat?.provider_id || "openai");
  const [ctxModel, setCtxModel] = useState(settings?.rag?.contextual?.context_model || settings?.chat?.model || "");
  const byId = useMemo(() => new Map(chunks.map((c) => [c.id, c])), [chunks]);
  const shown = chunks.filter((c) => !filter || c.text.toLowerCase().includes(filter.toLowerCase()) || c.section.toLowerCase().includes(filter.toLowerCase()));
  const withCtx = chunks.filter((c) => c.context).length;
  const withEmb = chunks.filter((c) => c.has_embedding).length;

  const test = async () => {
    if (!q.trim()) return;
    setBusy(true);
    try {
      setResult(await post("/api/retrieve", { doc_ids: [docId], question: q, engine }));
    } catch (e: any) {
      setResult({ trace: [{ stage: "error", message: e.message }], chunks: [], note: "" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="chunks-panel">
      <div className="stats-row">
        <span className="stat"><b>{chunks.length}</b> چانک</span>
        <span className="stat"><b>{withEmb}</b> با embedding</span>
        <span className="stat"><b>{withCtx}</b> با کانتکست</span>
        <span className="spacer" />
        <button className="chip" onClick={() => post(`/api/documents/${docId}/reindex`)}>{t("reindex")}</button>
        <button className="chip" onClick={() => post(`/api/documents/${docId}/embed`)}>{t("reembed")}</button>
      </div>
      <div className="card ctx-card">
        <b>{t("genContexts")}</b>
        <span className="muted small"> (برای روش کانتکستوال؛ برای هر چانک یک فراخوانی API)</span>
        <div className="row">
          <select value={ctxProvider} onChange={(e) => setCtxProvider(e.target.value)}>
            {providers.filter((p) => p.enabled).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <input dir="ltr" placeholder="model" value={ctxModel} onChange={(e) => setCtxModel(e.target.value)} list="ctx-models" />
          <datalist id="ctx-models">{(providers.find((p) => p.id === ctxProvider)?.models || []).map((m) => <option key={m} value={m} />)}</datalist>
          <button className="btn" disabled={!ctxModel} onClick={() => post(`/api/documents/${docId}/contextualize`, { provider_id: ctxProvider, model: ctxModel })}>شروع</button>
        </div>
      </div>
      <div className="card">
        <b>{t("testRetrieval")}</b> <span className="muted small">(بدون LLM؛ فقط می‌بینی کدام چانک‌ها و با چه امتیازی پیدا می‌شوند)</span>
        <div className="row">
          <input dir="auto" value={q} onChange={(e) => setQ(e.target.value)} placeholder="سؤال یا کلیدواژه" onKeyDown={(e) => e.key === "Enter" && test()} />
          <select value={engine} onChange={(e) => setEngine(e.target.value)}>
            <option value="hybrid">{t("hybrid")}</option>
            <option value="contextual">{t("contextual")}</option>
            <option value="full">{t("full")}</option>
          </select>
          <button className="btn" onClick={test} disabled={busy}>{busy ? "…" : "اجرا"}</button>
        </div>
        {result && <TracePanel steps={result.trace} onPick={(id) => { const c = byId.get(id); if (c) onPick(c); }} />}
      </div>
      <input className="filter" dir="auto" placeholder="فیلتر چانک‌ها…" value={filter} onChange={(e) => setFilter(e.target.value)} />
      <div className="chunk-list">
        {shown.map((c) => (
          <div key={c.id} className="chunk-card" onClick={() => onPick(c)}>
            <div className="chunk-meta">
              <span className="mono cite">C{c.id}</span>
              <span className="muted">ص{c.page_start}{c.page_end !== c.page_start ? `–${c.page_end}` : ""}</span>
              <span className="section" dir="ltr">{c.section || "—"}</span>
              <span className="spacer" />
              <span className="muted mono">{c.words}w</span>
              {c.has_embedding ? <span className="badge ok">emb</span> : <span className="badge">no emb</span>}
              {c.context ? <span className="badge ocr">ctx</span> : null}
              <ScoreChips scores={c.scores} />
            </div>
            {c.context && <div className="ctx" dir="ltr">↳ {c.context}</div>}
            <div className="chunk-text" dir="ltr">{c.text}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
