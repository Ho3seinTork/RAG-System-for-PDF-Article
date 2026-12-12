import { useMemo, useState } from "react";
import { renderMarkdown } from "../lib/markdown";
import { t } from "../lib/i18n";
import type { Chunk, EngineAnswer, TraceStep } from "../lib/types";

export const ENGINE_LABEL: Record<string, () => string> = {
  full: () => t("full"), hybrid: () => t("hybrid"), contextual: () => t("contextual"), agentic: () => t("agentic"), none: () => t("noEngine"),
};

export function AnswerView({ a, onCite }: { a: EngineAnswer; onCite: (chunk: Chunk) => void }) {
  const [showTrace, setShowTrace] = useState(false);
  const [showSources, setShowSources] = useState(false);
  const [showReasoning, setShowReasoning] = useState(false);
  const byId = useMemo(() => new Map(a.sources.map((s) => [s.id, s])), [a.sources]);
  const html = useMemo(
    () => renderMarkdown(a.text || (a.done ? "" : "…"), { citations: true }).replace(/class="cite" data-cid="(\d+)"/g, (m, id) =>
      byId.has(Number(id)) ? m : `class="cite missing" title="not among the retrieved sources" data-cid="${id}"`),
    [a.text, a.done, byId],
  );

  const onClick = (e: React.MouseEvent) => {
    const el = (e.target as HTMLElement).closest<HTMLElement>("button.cite");
    if (!el) return;
    const c = byId.get(Number(el.dataset.cid));
    if (c) onCite(c);
  };

  return (
    <div className="answer">
      <div className="answer-head">
        <span className="engine-tag">{ENGINE_LABEL[a.engine]?.() ?? a.engine}</span>
        {!a.done && !a.error && <span className="dots"><i /><i /><i /></span>}
        <span className="spacer" />
        {a.trace.length > 0 && <button className="chip" onClick={() => setShowTrace(!showTrace)}>{t("retrievalTrace")} ({a.trace.length})</button>}
        {a.sources.length > 0 && <button className="chip" onClick={() => setShowSources(!showSources)}>{t("sources")} ({a.sources.length})</button>}
        {a.reasoning && <button className="chip" onClick={() => setShowReasoning(!showReasoning)}>فکر مدل</button>}
        {a.text && <button className="chip" onClick={() => navigator.clipboard.writeText(a.text)}>{t("copy")}</button>}
      </div>
      {showTrace && <TracePanel steps={a.trace} onPick={(id) => { const c = byId.get(id); if (c) onCite(c); }} />}
      {showReasoning && <pre className="reasoning" dir="auto">{a.reasoning}</pre>}
      {a.error ? <div className="error-box" dir="auto">{a.error}</div> : <div className="md answer-body" dir="auto" onClick={onClick} dangerouslySetInnerHTML={{ __html: html }} />}
      {showSources && (
        <ol className="sources">
          {a.sources.map((s) => (
            <li key={s.id}>
              <button className="cite" onClick={() => onCite(s)}>C{s.id}</button>
              <span className="muted"> ص{s.page_start}{s.page_end !== s.page_start ? `–${s.page_end}` : ""} · {s.section || "—"}</span>
              <ScoreChips scores={s.scores} />
              <div className="src-text" dir="ltr">{s.text.slice(0, 400)}{s.text.length > 400 ? "…" : ""}</div>
            </li>
          ))}
        </ol>
      )}
      {a.done && a.usage && (
        <div className="usage muted mono" dir="ltr">
          in {a.usage.input} · out {a.usage.output} tokens{a.usage.estimated ? " (estimated)" : ""}
        </div>
      )}
    </div>
  );
}

export function ScoreChips({ scores }: { scores?: Record<string, unknown> }) {
  if (!scores) return null;
  return (
    <span className="scores mono" dir="ltr">
      {Object.entries(scores).map(([k, v]) => <span key={k} className="score">{k}: {typeof v === "number" ? +v.toFixed(4) : String(v)}</span>)}
    </span>
  );
}

export function TracePanel({ steps, onPick }: { steps: TraceStep[]; onPick: (chunkId: number) => void }) {
  return (
    <ol className="trace">
      {steps.map((s, i) => (
        <li key={i} className={`stage stage-${s.stage}`}>
          <div className="stage-head"><span className="stage-name mono">{s.stage}</span> <span dir="ltr">{s.message}</span></div>
          {s.thought && <div className="thought" dir="ltr">💭 {s.thought} {s.args && Object.keys(s.args).length ? <code>{JSON.stringify(s.args)}</code> : null}</div>}
          {s.items && s.items.length > 0 && (
            <table className="trace-items" dir="ltr">
              <tbody>
                {s.items.map((it, j) => (
                  <tr key={j} onClick={() => onPick(it.chunk_id)}>
                    <td className="mono">C{it.chunk_id}</td>
                    <td className="muted">{it.where}</td>
                    <td className="mono">{Object.entries(it).filter(([k]) => !["chunk_id", "doc_id", "where", "preview"].includes(k)).map(([k, v]) => `${k}=${typeof v === "number" ? +v.toFixed(4) : v}`).join(" ")}</td>
                    <td className="preview">{it.preview}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </li>
      ))}
    </ol>
  );
}
