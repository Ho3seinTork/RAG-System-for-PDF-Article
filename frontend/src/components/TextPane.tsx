import { memo, useEffect, useMemo, useRef, useState } from "react";
import { post, put } from "../lib/api";
import { pageBlocks, renderMarkdown } from "../lib/markdown";
import { t } from "../lib/i18n";
import type { Chunk, Highlight, Page } from "../lib/types";

type Props = {
  docId: number;
  pages: Page[];
  chunks: Chunk[];
  highlight: Highlight | null;
  syncPage: number | null;
  ocrStream: Record<number, string>;
  onBlockClick: (page: number, bbox: number[] | null) => void;
  onHoverBlock: (b: { page: number; bbox: number[] } | null) => void;
  onChanged: () => void;
  onJumpPdf: (page: number) => void;
};

const CHUNK_COLORS = ["#f3e3c3", "#e6eedb", "#e3e8f3", "#f3dfe0", "#ece3f3"];

export default function TextPane(p: Props) {
  const [showChunks, setShowChunks] = useState(false);
  const [sync, setSync] = useState(true);
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const scroller = useRef<HTMLDivElement>(null);

  // map (page, start) -> chunk ids, for chunk boundary colouring and citation highlight
  const chunkOf = useMemo(() => {
    const m = new Map<string, number[]>();
    for (const c of p.chunks) for (const b of c.boxes) {
      const k = `${b.page}:${b.start}`;
      m.set(k, [...(m.get(k) || []), c.id]);
    }
    return m;
  }, [p.chunks]);
  const chunkOrd = useMemo(() => new Map(p.chunks.map((c) => [c.id, c.ord])), [p.chunks]);

  const highlighted = useMemo(() => {
    const s = new Set<string>();
    if (p.highlight && p.highlight.docId === p.docId) for (const b of p.highlight.boxes) s.add(`${b.page}:${b.start}`);
    return s;
  }, [p.highlight, p.docId]);

  useEffect(() => {
    if (!p.highlight || p.highlight.docId !== p.docId || !p.highlight.boxes.length) return;
    const b = p.highlight.boxes[0];
    const el = scroller.current?.querySelector(`[data-key="${b.page}:${b.start}"]`) || scroller.current?.querySelector(`[data-pageno="${b.page}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [p.highlight?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!sync || p.syncPage == null) return;
    const el = scroller.current?.querySelector<HTMLElement>(`[data-pageno="${p.syncPage}"]`);
    if (el && scroller.current) scroller.current.scrollTo({ top: el.offsetTop - 8, behavior: "smooth" });
  }, [p.syncPage, sync]);

  const needsOcr = p.pages.filter((x) => x.method === "needs_ocr").map((x) => x.page_no);

  return (
    <div className="pane text-pane">
      <div className="pane-toolbar">
        <label className="toggle"><input type="checkbox" checked={sync} onChange={(e) => setSync(e.target.checked)} /> {t("sync")}</label>
        <label className="toggle"><input type="checkbox" checked={showChunks} onChange={(e) => setShowChunks(e.target.checked)} /> {t("showChunks")}</label>
        <span className="spacer" />
        {needsOcr.length > 0 && <button className="chip warn" onClick={() => post(`/api/documents/${p.docId}/ocr`, { pages: needsOcr })}>OCR {needsOcr.length} صفحه</button>}
        <button className="chip" onClick={() => post(`/api/documents/${p.docId}/ocr`, { pages: p.pages.map((x) => x.page_no) })}>{t("ocrAll")}</button>
        <a className="chip" href={`/api/documents/${p.docId}/export.md`} download>Markdown ⤓</a>
      </div>
      <div className="text-scroll" ref={scroller}>
        {p.pages.map((pg) => (
          <section key={pg.page_no} className="tpage" data-pageno={pg.page_no}>
            <header className="tpage-head">
              <button className="link mono" onClick={() => p.onJumpPdf(pg.page_no)}>صفحه {pg.page_no}</button>
              <MethodBadge page={pg} />
              <span className="spacer" />
              {editing === pg.page_no ? (
                <>
                  <button className="chip on" onClick={async () => { await put(`/api/documents/${p.docId}/pages/${pg.page_no}`, { markdown: draft }); setEditing(null); p.onChanged(); }}>{t("save")}</button>
                  <button className="chip" onClick={() => setEditing(null)}>{t("cancel")}</button>
                </>
              ) : (
                <>
                  <button className="chip" onClick={() => { setDraft(pg.markdown); setEditing(pg.page_no); }}>{t("edit")}</button>
                  <button className="chip" onClick={() => post(`/api/documents/${p.docId}/ocr`, { pages: [pg.page_no] })}>{t("ocrPage")}</button>
                  {pg.edited ? <button className="chip" onClick={() => post(`/api/documents/${p.docId}/pages/${pg.page_no}/revert`)}>{t("revert")}</button> : null}
                </>
              )}
            </header>
            {editing === pg.page_no ? (
              <textarea className="page-editor" dir="ltr" value={draft} onChange={(e) => setDraft(e.target.value)} rows={Math.min(40, draft.split("\n").length + 4)} />
            ) : p.ocrStream[pg.page_no] !== undefined && pg.method !== "text" && !pg.method.startsWith("ocr:") ? (
              <pre className="ocr-live" dir="ltr">{p.ocrStream[pg.page_no] || "…"}</pre>
            ) : (
              <PageBody page={pg} chunkOf={chunkOf} chunkOrd={chunkOrd} showChunks={showChunks} highlighted={highlighted}
                onBlockClick={p.onBlockClick} onHover={p.onHoverBlock} />
            )}
          </section>
        ))}
      </div>
    </div>
  );
}

function MethodBadge({ page }: { page: Page }) {
  const m = page.method;
  const label = m === "text" ? t("methodText") : m.startsWith("ocr:") ? `${t("methodOcr")} · ${m.slice(4)}` : m === "needs_ocr" ? t("methodNeedsOcr") : m === "ocr_running" ? "OCR…" : t("methodPending");
  const cls = m === "text" ? "badge ok" : m.startsWith("ocr") ? "badge ocr" : m === "needs_ocr" ? "badge warn" : "badge";
  return (
    <>
      <span className={cls}>{label}</span>
      {page.edited ? <span className="badge edited">{t("edited")}</span> : null}
    </>
  );
}

const PageBody = memo(function PageBody({ page, chunkOf, chunkOrd, showChunks, highlighted, onBlockClick, onHover }: {
  page: Page; chunkOf: Map<string, number[]>; chunkOrd: Map<number, number>; showChunks: boolean; highlighted: Set<string>;
  onBlockClick: (page: number, bbox: number[] | null) => void; onHover: (b: { page: number; bbox: number[] } | null) => void;
}) {
  const blocks = useMemo(() => pageBlocks(page.markdown, page.boxes, !!page.edited), [page.markdown, page.boxes, page.edited]);
  if (!page.markdown.trim()) {
    return <div className="empty-page muted">{page.method === "needs_ocr" ? "این صفحه لایه متن ندارد. «OCR این صفحه» را بزن." : "متنی استخراج نشده."}</div>;
  }
  let lastChunk = -1;
  return (
    <div className="tpage-body md" dir="ltr">
      {blocks.map((b) => {
        const key = `${page.page_no}:${b.start}`;
        const cids = chunkOf.get(key) || [];
        const first = cids[0];
        const ord = first != null ? chunkOrd.get(first) ?? 0 : 0;
        const startsChunk = showChunks && first != null && first !== lastChunk;
        if (first != null) lastChunk = first;
        return (
          <div key={key} data-key={key}
            className={`blk${highlighted.has(key) ? " hl" : ""}${b.bbox ? " linked" : ""}`}
            style={showChunks && first != null ? { background: CHUNK_COLORS[ord % CHUNK_COLORS.length] } : undefined}
            onClick={() => onBlockClick(page.page_no, b.bbox)}
            onMouseEnter={() => b.bbox && onHover({ page: page.page_no, bbox: b.bbox })}
            onMouseLeave={() => onHover(null)}>
            {startsChunk && <span className="chunk-tag mono">C{first}{cids.length > 1 ? ` +C${cids[1]}` : ""}</span>}
            <div dangerouslySetInnerHTML={{ __html: renderMarkdown(b.text) }} />
          </div>
        );
      })}
    </div>
  );
});
