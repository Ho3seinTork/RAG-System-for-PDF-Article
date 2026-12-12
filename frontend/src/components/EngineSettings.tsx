import { useState } from "react";
import { put } from "../lib/api";
import { ENGINE_LABEL } from "./AnswerView";

type Field = { key: string; label: string; type: "bool" | "int" | "float"; min?: number; max?: number; step?: number };

const FIELDS: Record<string, Field[]> = {
  full: [],
  hybrid: [
    { key: "bm25", label: "جستجوی کلیدواژه BM25", type: "bool" },
    { key: "dense", label: "جستجوی برداری (embedding)", type: "bool" },
    { key: "rerank", label: "ری‌رنکر cross-encoder", type: "bool" },
    { key: "candidates", label: "تعداد کاندید پیش از ری‌رنک", type: "int", min: 5, max: 200 },
    { key: "top_k", label: "تعداد چانک نهایی", type: "int", min: 1, max: 40 },
    { key: "rrf_k", label: "ثابت RRF (k)", type: "int", min: 1, max: 200 },
    { key: "bm25_weight", label: "وزن BM25 در ادغام", type: "float", min: 0, max: 5, step: 0.1 },
    { key: "dense_weight", label: "وزن برداری در ادغام", type: "float", min: 0, max: 5, step: 0.1 },
  ],
  contextual: [
    { key: "candidates", label: "تعداد کاندید", type: "int", min: 5, max: 200 },
    { key: "top_k", label: "تعداد چانک نهایی", type: "int", min: 1, max: 40 },
    { key: "expand_to_section", label: "گسترش به کل بخش (parent)", type: "bool" },
    { key: "max_section_words", label: "حداکثر کلمه بخش برای گسترش", type: "int", min: 100, max: 10000 },
  ],
  agentic: [
    { key: "max_steps", label: "حداکثر قدم ایجنت", type: "int", min: 1, max: 20 },
    { key: "search_top_k", label: "نتیجه هر جستجو", type: "int", min: 1, max: 20 },
  ],
};

export default function EngineSettings({ engine, settings, onSave, onClose }: { engine: string; settings: any; onSave: (s: any) => void; onClose: () => void }) {
  const rag = settings?.rag || {};
  const [vals, setVals] = useState<any>(engine === "full" ? { full_context_max_chars: rag.full_context_max_chars } : { ...(rag[engine] || {}) });
  const fields = engine === "full" ? [{ key: "full_context_max_chars", label: "حداکثر کاراکتر (بیشتر از این، ترکیبی می‌شود)", type: "int" as const, min: 10000, max: 4000000 }] : FIELDS[engine];

  const save = async () => {
    const patch = engine === "full" ? { rag: vals } : { rag: { [engine]: vals } };
    onSave(await put("/api/settings", patch));
    onClose();
  };

  return (
    <div className="engine-settings card">
      <div className="card-head"><b>{ENGINE_LABEL[engine]()}</b><span className="spacer" /><button className="ghost tiny" onClick={onClose}>×</button></div>
      <p className="muted small">{DESCRIPTIONS[engine]}</p>
      <div className="form-grid">
        {fields.map((f) => (
          <label key={f.key} className="field">
            <span>{f.label}</span>
            {f.type === "bool" ? (
              <input type="checkbox" checked={!!vals[f.key]} onChange={(e) => setVals({ ...vals, [f.key]: e.target.checked })} />
            ) : (
              <input type="number" dir="ltr" min={f.min} max={f.max} step={f.step || 1} value={vals[f.key] ?? ""}
                onChange={(e) => setVals({ ...vals, [f.key]: f.type === "int" ? parseInt(e.target.value || "0") : parseFloat(e.target.value || "0") })} />
            )}
          </label>
        ))}
      </div>
      <div className="card-foot"><button className="btn primary" onClick={save}>ذخیره</button></div>
    </div>
  );
}

const DESCRIPTIONS: Record<string, string> = {
  full: "کل متن مقاله با شماره چانک‌ها به مدل داده می‌شود. برای یک مقاله که در کانتکست مدل جا می‌شود، دقیق‌ترین حالت است.",
  hybrid: "جستجوی کلیدواژه و برداری جدا اجرا می‌شوند، با RRF ادغام می‌شوند و ری‌رنکر محلی ترتیب نهایی را می‌سازد. هر مرحله را می‌توانی خاموش کنی.",
  contextual: "به هر چانک یک جمله توضیح جایگاهش در مقاله (نوشته LLM) اضافه می‌شود، جستجو روی آن انجام می‌شود و نتیجه به کل بخش گسترش پیدا می‌کند. اول در تب چانک‌ها «تولید کانتکست» را بزن.",
  agentic: "مدل خودش با ابزارهای جستجو، خواندن بخش و خواندن صفحه در مقاله می‌گردد تا شواهد کافی جمع کند؛ هر قدمش در روند بازیابی دیده می‌شود.",
};
