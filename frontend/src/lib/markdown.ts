import MarkdownIt from "markdown-it";
import texmath from "markdown-it-texmath";
import katex from "katex";
import DOMPurify from "dompurify";

const md = new MarkdownIt({ html: true, linkify: true, breaks: false });
md.use(texmath, { engine: katex, delimiters: ["dollars", "brackets"], katexOptions: { throwOnError: false, output: "html" } });

/** Citation markers like [C12] become clickable chips. */
export const CITE_RE = /\[C(\d+)\]/g;

export function citationIds(text: string): number[] {
  const out: number[] = [];
  for (const m of text.matchAll(CITE_RE)) {
    const id = Number(m[1]);
    if (!out.includes(id)) out.push(id);
  }
  return out;
}

export function renderMarkdown(text: string, opts: { citations?: boolean } = {}): string {
  let src = text;
  if (opts.citations) {
    src = src.replace(CITE_RE, (_m, id) => `<cite-chip data-cid="${id}"></cite-chip>`);
  }
  let html = md.render(src);
  if (opts.citations) {
    html = html.replace(/<cite-chip data-cid="(\d+)"><\/cite-chip>/g, (_m, id) => `<button class="cite" data-cid="${id}">C${id}</button>`);
  }
  return DOMPurify.sanitize(html, { ADD_ATTR: ["data-cid", "aria-hidden", "encoding"], ADD_TAGS: ["semantics", "annotation"] });
}

/** Split a page's markdown into blocks using the extraction boxes, so each block can be linked to the PDF. */
export function pageBlocks(markdown: string, boxes: { start: number; end: number; bbox: number[]; cls: string }[], edited: boolean) {
  if (!edited && boxes.length) {
    const sorted = [...boxes].sort((a, b) => a.start - b.start);
    return sorted
      .filter((b) => b.cls !== "header" && b.cls !== "footer")
      .map((b) => ({ text: markdown.slice(b.start, b.end), start: b.start, end: b.end, bbox: b.bbox }))
      .filter((b) => b.text.trim());
  }
  const out: { text: string; start: number; end: number; bbox: number[] | null }[] = [];
  const re = /\S[\s\S]*?(?=\n\s*\n|$)/g;
  let m;
  while ((m = re.exec(markdown))) {
    out.push({ text: m[0], start: m.index, end: m.index + m[0].length, bbox: null });
    if (re.lastIndex === m.index) re.lastIndex++;
  }
  return out;
}
