import { useEffect, useMemo, useRef, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import type { Highlight, Page } from "../lib/types";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

type Props = {
  docId: number;
  pages: Page[];
  highlight: Highlight | null;
  hoverBox: { page: number; bbox: number[] } | null;
  onVisiblePage: (n: number) => void;
  jumpTo: { page: number; nonce: number } | null;
};

export default function PdfPane({ docId, pages, highlight, hoverBox, onVisiblePage, jumpTo }: Props) {
  const [pdf, setPdf] = useState<pdfjs.PDFDocumentProxy | null>(null);
  const [zoom, setZoom] = useState(1.0);
  const [fitWidth, setFitWidth] = useState(true);
  const [width, setWidth] = useState(600);
  const [current, setCurrent] = useState(1);
  const scroller = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setPdf(null);
    setError("");
    const task = pdfjs.getDocument({ url: `/api/documents/${docId}/file` });
    task.promise.then((d) => !cancelled && setPdf(d)).catch((e) => setError(String(e)));
    return () => {
      cancelled = true;
      task.destroy();
    };
  }, [docId]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth - 32));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const baseW = pages[0]?.width || 612;
  const scale = fitWidth ? Math.max(0.3, width / baseW) : zoom;

  // which page is in view
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const onScroll = () => {
      const kids = Array.from(el.querySelectorAll<HTMLElement>(".pdf-page"));
      const mid = el.scrollTop + el.clientHeight / 3;
      let n = 1;
      for (const k of kids) if (k.offsetTop <= mid) n = Number(k.dataset.page);
      setCurrent(n);
      onVisiblePage(n);
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [onVisiblePage, pdf]);

  const scrollToPage = (page: number, y = 0) => {
    const el = scroller.current?.querySelector<HTMLElement>(`.pdf-page[data-page="${page}"]`);
    if (el && scroller.current) scroller.current.scrollTo({ top: el.offsetTop + y * scale - 60, behavior: "smooth" });
  };

  useEffect(() => {
    if (!highlight || highlight.docId !== docId) return;
    const first = highlight.boxes[0];
    if (first) scrollToPage(first.page, first.bbox ? first.bbox[1] : 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlight?.nonce]);

  useEffect(() => {
    if (jumpTo) scrollToPage(jumpTo.page);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jumpTo?.nonce]);

  return (
    <div className="pane pdf-pane">
      <div className="pane-toolbar" dir="ltr">
        <button className="ghost" onClick={() => { setFitWidth(false); setZoom(Math.max(0.4, +(scale - 0.15).toFixed(2))); }} title="Zoom out">−</button>
        <span className="muted mono">{Math.round(scale * 100)}%</span>
        <button className="ghost" onClick={() => { setFitWidth(false); setZoom(Math.min(4, +(scale + 0.15).toFixed(2))); }} title="Zoom in">+</button>
        <button className={fitWidth ? "chip on" : "chip"} onClick={() => setFitWidth(true)}>Fit</button>
        <span className="spacer" />
        <span className="muted mono">{current} / {pages.length}</span>
      </div>
      <div className="pdf-scroll" ref={scroller}>
        {error && <div className="error-box">{error}</div>}
        {pdf && pages.map((p) => (
          <PdfPage key={p.page_no} pdf={pdf} page={p} scale={scale}
            highlights={highlight && highlight.docId === docId ? highlight.boxes.filter((b) => b.page === p.page_no && b.bbox) : []}
            hover={hoverBox && hoverBox.page === p.page_no ? hoverBox.bbox : null}
            nonce={highlight?.nonce ?? 0} />
        ))}
      </div>
    </div>
  );
}

function PdfPage({ pdf, page, scale, highlights, hover, nonce }: {
  pdf: pdfjs.PDFDocumentProxy; page: Page; scale: number; highlights: { bbox: number[] | null }[]; hover: number[] | null; nonce: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const textLayer = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const w = (page.width || 612) * scale;
  const h = (page.height || 792) * scale;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setVisible(e.isIntersecting), { rootMargin: "800px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    let renderTask: any = null;
    let tl: pdfjs.TextLayer | null = null;
    (async () => {
      const pg = await pdf.getPage(page.page_no);
      if (cancelled || !canvas.current || !textLayer.current) return;
      const vp = pg.getViewport({ scale });
      const ratio = window.devicePixelRatio || 1;
      const c = canvas.current;
      c.width = Math.floor(vp.width * ratio);
      c.height = Math.floor(vp.height * ratio);
      c.style.width = `${vp.width}px`;
      c.style.height = `${vp.height}px`;
      const ctx = c.getContext("2d")!;
      renderTask = pg.render({ canvasContext: ctx, canvas: c, viewport: vp, transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined } as any);
      await renderTask.promise.catch(() => undefined);
      if (cancelled) return;
      textLayer.current.innerHTML = "";
      textLayer.current.style.setProperty("--scale-factor", String(scale));
      tl = new pdfjs.TextLayer({ textContentSource: await pg.getTextContent(), container: textLayer.current, viewport: vp });
      await tl.render().catch(() => undefined);
    })();
    return () => {
      cancelled = true;
      renderTask?.cancel?.();
      tl?.cancel?.();
    };
  }, [visible, scale, pdf, page.page_no]);

  const boxes = useMemo(() => highlights.filter((b) => b.bbox) as { bbox: number[] }[], [highlights]);

  return (
    <div className="pdf-page" data-page={page.page_no} ref={ref} style={{ width: w, height: h }}>
      <canvas ref={canvas} />
      <div className="textLayer" ref={textLayer} />
      {boxes.map((b, i) => (
        <div key={`${nonce}-${i}`} className="hl-box flash"
          style={{ left: b.bbox[0] * scale - 3, top: b.bbox[1] * scale - 3, width: (b.bbox[2] - b.bbox[0]) * scale + 6, height: (b.bbox[3] - b.bbox[1]) * scale + 6 }} />
      ))}
      {hover && (
        <div className="hover-box" style={{ left: hover[0] * scale - 2, top: hover[1] * scale - 2, width: (hover[2] - hover[0]) * scale + 4, height: (hover[3] - hover[1]) * scale + 4 }} />
      )}
      <div className="page-num">{page.page_no}</div>
    </div>
  );
}
