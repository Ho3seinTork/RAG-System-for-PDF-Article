import { useRef } from "react";
import { del, patch, post, uploadPdf } from "../lib/api";
import { t } from "../lib/i18n";
import type { Doc } from "../lib/types";

type Props = {
  docs: Doc[];
  current: number | null;
  multi: number[];
  onOpen: (id: number) => void;
  onToggleMulti: (id: number) => void;
  onChanged: () => void;
};

export default function Library({ docs, current, multi, onOpen, onToggleMulti, onChanged }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const onFiles = async (files: FileList | null) => {
    if (!files) return;
    for (const f of Array.from(files)) {
      try {
        const r = await uploadPdf(f);
        onOpen(r.doc_id);
      } catch (e: any) {
        alert(`${f.name}: ${e.message}`);
      }
    }
    onChanged();
  };
  return (
    <aside className="library">
      <div className="lib-head">
        <b>{t("library")}</b>
        <span className="spacer" />
        <button className="btn primary small" onClick={() => input.current?.click()}>+ {t("upload")}</button>
        <input ref={input} type="file" accept="application/pdf" multiple hidden onChange={(e) => onFiles(e.target.files)} />
      </div>
      <p className="muted small">برای پرسش از چند مقاله با هم، تیک کنار هر مقاله را بزن.</p>
      <ul className="doc-list">
        {docs.map((d) => (
          <li key={d.id} className={d.id === current ? "active" : ""}>
            <input type="checkbox" checked={multi.includes(d.id)} onChange={() => onToggleMulti(d.id)} title="در پرسش چندمقاله‌ای" />
            <button className="doc-title" dir="auto" onClick={() => onOpen(d.id)}>{d.title}</button>
            <div className="doc-meta muted small">
              <span>{d.page_count} ص</span>
              <span>{d.chunk_count ?? 0} چانک</span>
              <span className={`status s-${d.status}`}>{statusLabel(d.status)}</span>
              <span className="spacer" />
              <button className="ghost tiny" title={t("rename")} onClick={async () => { const n = prompt(t("rename"), d.title); if (n) { await patch(`/api/documents/${d.id}`, { title: n }); onChanged(); } }}>✎</button>
              <button className="ghost tiny" title="پردازش دوباره" onClick={() => post(`/api/documents/${d.id}/reprocess`)}>⟳</button>
              <button className="ghost tiny" title={t("delete")} onClick={async () => { if (confirm(`${t("delete")}: ${d.title}?`)) { await del(`/api/documents/${d.id}`); onChanged(); } }}>🗑</button>
            </div>
          </li>
        ))}
      </ul>
    </aside>
  );
}

function statusLabel(s: string) {
  return ({ new: "تازه", extracting: "در حال استخراج", ready: "آماده" } as Record<string, string>)[s] || s;
}
