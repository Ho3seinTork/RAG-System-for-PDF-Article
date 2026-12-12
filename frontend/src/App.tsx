import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { get, uploadPdf } from "./lib/api";
import { setLang, t } from "./lib/i18n";
import type { BusEvent, Chunk, Doc, Highlight, Job, Page, Prompt, Provider } from "./lib/types";
import ActivityDrawer from "./components/ActivityDrawer";
import ChatPane from "./components/ChatPane";
import ChunksPanel from "./components/ChunksPanel";
import Library from "./components/Library";
import PdfPane from "./components/PdfPane";
import SelectionMenu from "./components/SelectionMenu";
import Settings from "./components/Settings";
import TextPane from "./components/TextPane";

const ACTION_PROMPTS: Record<string, string> = {
  explain: "Explain this passage simply in {language}, defining each technical term.",
  translate: "Translate this passage into fluent academic {language}, keeping formulas and technical terms.",
  formula: "Explain this formula step by step in {language}: what each symbol means and what it computes.",
  ask: "",
};

export default function App() {
  const [settings, setSettings] = useState<any>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [prompts, setPrompts] = useState<Prompt[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [docId, setDocId] = useState<number | null>(null);
  const [multi, setMulti] = useState<number[]>([]);
  const [pages, setPages] = useState<Page[]>([]);
  const [chunks, setChunks] = useState<Chunk[]>([]);
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const [hoverBox, setHoverBox] = useState<{ page: number; bbox: number[] } | null>(null);
  const [visiblePage, setVisiblePage] = useState(1);
  const [jumpTo, setJumpTo] = useState<{ page: number; nonce: number } | null>(null);
  const [middleTab, setMiddleTab] = useState<"text" | "chunks">("text");
  const [showLib, setShowLib] = useState(true);
  const [showActivity, setShowActivity] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [events, setEvents] = useState<BusEvent[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [ocrStream, setOcrStream] = useState<Record<number, string>>({});
  const [downloads, setDownloads] = useState<Record<string, BusEvent>>({});
  const [injected, setInjected] = useState<{ text: string; selection: string; nonce: number } | null>(null);
  const [widths, setWidths] = useState<[number, number, number]>([36, 30, 34]);
  const [dragOver, setDragOver] = useState(false);
  const docIdRef = useRef<number | null>(null);
  docIdRef.current = docId;

  const loadSettings = useCallback(async () => {
    const [s, p, pr] = await Promise.all([get("/api/settings"), get("/api/providers"), get("/api/prompts")]);
    setSettings(s);
    setProviders(p);
    setPrompts(pr);
    setLang(s.ui.lang);
    document.documentElement.dir = s.ui.lang === "fa" ? "rtl" : "ltr";
  }, []);
  const loadDocs = useCallback(async () => setDocs(await get("/api/documents")), []);
  const loadDoc = useCallback(async (id: number) => {
    const [pg, ch] = await Promise.all([get(`/api/documents/${id}/pages`), get(`/api/documents/${id}/chunks`)]);
    if (docIdRef.current !== id) return;
    setPages(pg);
    setChunks(ch);
  }, []);

  useEffect(() => {
    loadSettings();
    loadDocs();
    get("/api/jobs").then(setJobs);
    get("/api/events/history").then((h) => setEvents(h.slice(-600)));
  }, [loadSettings, loadDocs]);

  useEffect(() => {
    if (docId != null) {
      setPages([]);
      setChunks([]);
      setOcrStream({});
      loadDoc(docId);
    }
  }, [docId, loadDoc]);

  // live events from the backend
  useEffect(() => {
    const es = new EventSource("/api/events");
    let refreshTimer: any = null;
    const refresh = (id: number) => {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(() => {
        if (docIdRef.current === id) loadDoc(id);
        loadDocs();
      }, 300);
    };
    es.onmessage = (m) => {
      const ev: BusEvent = JSON.parse(m.data);
      setEvents((list) => (list.length > 1500 ? [...list.slice(-1000), ev] : [...list, ev]));
      if (ev.kind === "job") {
        setJobs((js) => [ev.job, ...js.filter((j) => j.id !== ev.job.id)].slice(0, 50));
        if (ev.job.status === "running") setShowActivity((s) => s || ev.job.kind === "ocr");
      } else if (ev.kind === "ocr_stream" && ev.doc_id === docIdRef.current) {
        setOcrStream((o) => ({ ...o, [ev.page]: ev.text }));
      } else if ((ev.kind === "page" || ev.kind === "doc" || ev.kind === "chunk") && ev.doc_id != null) {
        refresh(ev.doc_id);
      } else if (ev.kind === "download") {
        setDownloads((d) => ({ ...d, [ev.model_id]: { ...d[ev.model_id], ...ev } }));
      }
    };
    return () => es.close();
  }, [loadDoc, loadDocs]);

  const docIds = useMemo(() => (multi.length ? Array.from(new Set([...(docId ? [docId] : []), ...multi])) : docId ? [docId] : []), [multi, docId]);
  const currentDoc = docs.find((d) => d.id === docId);

  const cite = useCallback((c: Chunk) => {
    if (c.doc_id !== docIdRef.current) setDocId(c.doc_id);
    setHighlight({ docId: c.doc_id, boxes: c.boxes.length ? c.boxes : [{ page: c.page_start, bbox: null }], nonce: Date.now() });
  }, []);

  const onBlockClick = useCallback((page: number, bbox: number[] | null) => {
    if (docIdRef.current == null) return;
    setHighlight({ docId: docIdRef.current, boxes: [{ page, bbox }], nonce: Date.now() });
  }, []);

  const onSelAction = (kind: string, text: string) => {
    setInjected({ text: ACTION_PROMPTS[kind] || "", selection: text, nonce: Date.now() });
  };

  const startDrag = (idx: 0 | 1) => (e: React.MouseEvent) => {
    e.preventDefault();
    const total = (e.currentTarget.parentElement as HTMLElement).clientWidth;
    const x0 = e.clientX;
    const w0 = [...widths] as [number, number, number];
    const move = (ev: MouseEvent) => {
      const d = ((ev.clientX - x0) / total) * 100;
      const w = [...w0] as [number, number, number];
      w[idx] = Math.max(15, w0[idx] + d);
      w[idx + 1] = Math.max(15, w0[idx + 1] - d);
      setWidths(w);
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };

  const onDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    for (const f of Array.from(e.dataTransfer.files)) {
      if (f.name.toLowerCase().endsWith(".pdf")) {
        const r = await uploadPdf(f);
        setDocId(r.doc_id);
      }
    }
    loadDocs();
  };

  const runningJobs = jobs.filter((j) => j.status === "running" || j.status === "queued").length;

  if (!settings) return <div className="boot">RAG System for PDF Article…</div>;

  return (
    <div className={`app${dragOver ? " drag" : ""}`} onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)} onDrop={onDrop}>
      <header className="topbar">
        <button className="ghost" onClick={() => setShowLib(!showLib)} title={t("library")}>☰</button>
        <img src="/icon.svg" alt="" width={24} height={24} />
        <span className="brand">RAG System for PDF Article</span>
        <span className="doc-name" dir="auto">{currentDoc?.title}</span>
        {docIds.length > 1 && <span className="badge ocr">{docIds.length} مقاله در پرسش</span>}
        <span className="spacer" />
        <button className={showActivity ? "chip on" : "chip"} onClick={() => setShowActivity(!showActivity)}>
          {t("activity")} {runningJobs > 0 && <span className="pulse">{runningJobs}</span>}
        </button>
        <button className="chip" onClick={() => setShowSettings(true)}>⚙ {t("settings")}</button>
      </header>
      <div className="body">
        {showLib && (
          <Library docs={docs} current={docId} multi={multi} onOpen={(id) => setDocId(id)}
            onToggleMulti={(id) => setMulti((m) => (m.includes(id) ? m.filter((x) => x !== id) : [...m, id]))} onChanged={loadDocs} />
        )}
        <main className="columns" dir="ltr">
          {docId == null ? (
            <div className="welcome" dir="rtl">
              <img src="/icon.svg" alt="" width={72} height={72} />
              <h2>RAG System for PDF Article</h2>
              <p>{t("noDoc")}</p>
              <p className="muted small">متن PDFهای دیجیتال مستقیم خوانده می‌شود؛ صفحه‌های اسکن‌شده با مدل OCR محلی (llama.cpp) خوانده می‌شوند. برای OCR و جستجوی برداری، از تنظیمات › مدل‌های محلی، مدل‌ها را دانلود کن.</p>
            </div>
          ) : (
            <>
              <div className="col" style={{ width: `${widths[0]}%` }}>
                <PdfPane docId={docId} pages={pages} highlight={highlight} hoverBox={hoverBox} onVisiblePage={setVisiblePage} jumpTo={jumpTo} />
              </div>
              <div className="splitter" onMouseDown={startDrag(0)} />
              <div className="col" style={{ width: `${widths[1]}%` }} dir="rtl">
                <div className="mid-tabs">
                  <button className={middleTab === "text" ? "tab on" : "tab"} onClick={() => setMiddleTab("text")}>{t("text")}</button>
                  <button className={middleTab === "chunks" ? "tab on" : "tab"} onClick={() => setMiddleTab("chunks")}>{t("chunks")} ({chunks.length})</button>
                </div>
                {middleTab === "text" ? (
                  <TextPane docId={docId} pages={pages} chunks={chunks} highlight={highlight} syncPage={visiblePage} ocrStream={ocrStream}
                    onBlockClick={onBlockClick} onHoverBlock={setHoverBox} onChanged={() => loadDoc(docId)}
                    onJumpPdf={(page) => setJumpTo({ page, nonce: Date.now() })} />
                ) : (
                  <ChunksPanel docId={docId} chunks={chunks} providers={providers} settings={settings} onPick={cite} />
                )}
              </div>
              <div className="splitter" onMouseDown={startDrag(1)} />
              <div className="col" style={{ width: `${widths[2]}%` }} dir="rtl">
                <ChatPane docIds={docIds} page={visiblePage} settings={settings} onSettings={(s) => (s ? setSettings(s) : loadSettings())}
                  providers={providers} prompts={prompts} injected={injected} onCite={cite} />
              </div>
            </>
          )}
        </main>
      </div>
      {showActivity && <ActivityDrawer events={events} jobs={jobs} onClose={() => setShowActivity(false)} />}
      {showSettings && <Settings settings={settings} providers={providers} prompts={prompts} downloads={downloads}
        onChanged={loadSettings} onClose={() => setShowSettings(false)} />}
      <SelectionMenu onAction={onSelAction} />
      {dragOver && <div className="drop-hint">{t("dropHere")}</div>}
    </div>
  );
}
