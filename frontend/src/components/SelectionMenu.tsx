import { useEffect, useState } from "react";
import { t } from "../lib/i18n";

/** Floating menu over selected text in the PDF or the text panel. */
export default function SelectionMenu({ onAction }: { onAction: (kind: "explain" | "translate" | "ask" | "formula", text: string) => void }) {
  const [sel, setSel] = useState<{ text: string; x: number; y: number } | null>(null);

  useEffect(() => {
    const onUp = () => {
      setTimeout(() => {
        const s = window.getSelection();
        const text = s?.toString().trim() || "";
        if (!s || !text || s.rangeCount === 0) return setSel(null);
        const node = s.anchorNode instanceof Element ? s.anchorNode : s.anchorNode?.parentElement;
        if (!node?.closest(".pdf-scroll, .text-scroll")) return setSel(null);
        const r = s.getRangeAt(0).getBoundingClientRect();
        setSel({ text, x: r.left + r.width / 2, y: r.top });
      }, 10);
    };
    const onDown = (e: MouseEvent) => {
      if (!(e.target as HTMLElement).closest(".sel-menu")) setSel(null);
    };
    document.addEventListener("mouseup", onUp);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("mouseup", onUp);
      document.removeEventListener("mousedown", onDown);
    };
  }, []);

  if (!sel) return null;
  const act = (k: "explain" | "translate" | "ask" | "formula") => {
    onAction(k, sel.text);
    setSel(null);
    window.getSelection()?.removeAllRanges();
  };
  return (
    <div className="sel-menu" style={{ left: Math.max(8, sel.x - 160), top: Math.max(8, sel.y - 46) }}>
      <button onClick={() => act("explain")}>{t("explain")}</button>
      <button onClick={() => act("translate")}>{t("translate")}</button>
      <button onClick={() => act("formula")}>{t("formula")}</button>
      <button onClick={() => act("ask")}>{t("askAbout")}</button>
    </div>
  );
}
