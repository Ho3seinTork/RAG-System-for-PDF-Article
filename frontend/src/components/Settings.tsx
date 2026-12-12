import { useEffect, useState } from "react";
import { del, get, post, put } from "../lib/api";
import type { BusEvent, LocalModel, Prompt, Provider } from "../lib/types";

type Props = {
  settings: any;
  providers: Provider[];
  prompts: Prompt[];
  downloads: Record<string, BusEvent>;
  onChanged: () => void;
  onClose: () => void;
};

const TABS = [
  ["providers", "سرویس‌های API"],
  ["local", "مدل‌های محلی و OCR"],
  ["retrieval", "بازیابی و چانک"],
  ["prompts", "پرامپت‌ها"],
  ["usage", "مصرف"],
  ["general", "عمومی"],
] as const;

export default function Settings(p: Props) {
  const [tab, setTab] = useState<string>("providers");
  return (
    <div className="modal-back" onClick={p.onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <b>تنظیمات</b>
          <nav className="tabs">{TABS.map(([k, l]) => <button key={k} className={tab === k ? "tab on" : "tab"} onClick={() => setTab(k)}>{l}</button>)}</nav>
          <span className="spacer" />
          <button className="ghost" onClick={p.onClose}>×</button>
        </div>
        <div className="modal-body">
          {tab === "providers" && <Providers {...p} />}
          {tab === "local" && <LocalModels {...p} />}
          {tab === "retrieval" && <Retrieval {...p} />}
          {tab === "prompts" && <Prompts {...p} />}
          {tab === "usage" && <Usage />}
          {tab === "general" && <General {...p} />}
        </div>
      </div>
    </div>
  );
}

function Providers({ providers, onChanged }: Props) {
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [test, setTest] = useState<Record<string, string>>({});
  const [models, setModels] = useState<Record<string, string>>({});
  const [adding, setAdding] = useState({ name: "", base_url: "", kind: "openai" });
  return (
    <div>
      <p className="muted">کلیدها در Windows Credential Manager ذخیره می‌شوند، نه در فایل. هر سرویس سازگار با OpenAI (vLLM، Together، Fireworks، پراکسی شخصی و…) را هم با «افزودن سرویس» اضافه کن.</p>
      <table className="grid">
        <thead><tr><th>سرویس</th><th>آدرس</th><th>کلید API</th><th>آزمایش</th><th /></tr></thead>
        <tbody>
          {providers.map((pr) => (
            <tr key={pr.id}>
              <td><label className="toggle"><input type="checkbox" checked={pr.enabled} onChange={async (e) => { await put(`/api/providers/${pr.id}`, { ...pr, enabled: e.target.checked }); onChanged(); }} /> {pr.name}</label><div className="muted small mono">{pr.kind}</div></td>
              <td><input dir="ltr" className="mono small" defaultValue={pr.base_url} onBlur={async (e) => { if (e.target.value !== pr.base_url) { await put(`/api/providers/${pr.id}`, { ...pr, base_url: e.target.value }); onChanged(); } }} /></td>
              <td>
                <div className="row">
                  <input type="password" dir="ltr" placeholder={pr.has_key ? "•••••• (ذخیره شده)" : pr.needs_key ? "کلید" : "لازم نیست"} value={keys[pr.id] || ""} onChange={(e) => setKeys({ ...keys, [pr.id]: e.target.value })} />
                  <button className="chip" disabled={!keys[pr.id]} onClick={async () => { await put(`/api/providers/${pr.id}/key`, { key: keys[pr.id] }); setKeys({ ...keys, [pr.id]: "" }); onChanged(); }}>ذخیره</button>
                  {pr.has_key && <button className="ghost tiny" title="حذف کلید" onClick={async () => { await put(`/api/providers/${pr.id}/key`, { key: "" }); onChanged(); }}>×</button>}
                </div>
              </td>
              <td>
                <div className="row">
                  <input dir="ltr" className="small" placeholder="model" list={`m-${pr.id}`} value={models[pr.id] || ""} onChange={(e) => setModels({ ...models, [pr.id]: e.target.value })} />
                  <datalist id={`m-${pr.id}`}>{pr.models.map((m) => <option key={m} value={m} />)}</datalist>
                  <button className="chip" onClick={async () => { try { await get(`/api/providers/${pr.id}/models`); onChanged(); setTest({ ...test, [pr.id]: "فهرست مدل‌ها گرفته شد" }); } catch (e: any) { setTest({ ...test, [pr.id]: e.message }); } }}>مدل‌ها ↻</button>
                  <button className="chip" disabled={!models[pr.id]} onClick={async () => { setTest({ ...test, [pr.id]: "…" }); const r = await post(`/api/providers/${pr.id}/test`, { model: models[pr.id] }); setTest({ ...test, [pr.id]: r.ok ? `✓ ${r.reply} (${r.seconds}s)` : `✗ ${r.error}` }); }}>تست</button>
                </div>
                <div className="small" dir="ltr">{test[pr.id]}</div>
              </td>
              <td>{pr.custom && <button className="ghost tiny" onClick={async () => { await del(`/api/providers/${pr.id}`); onChanged(); }}>🗑</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="card">
        <b>افزودن سرویس</b>
        <div className="row">
          <input placeholder="نام" value={adding.name} onChange={(e) => setAdding({ ...adding, name: e.target.value })} />
          <input dir="ltr" placeholder="https://host/v1" value={adding.base_url} onChange={(e) => setAdding({ ...adding, base_url: e.target.value })} />
          <select value={adding.kind} onChange={(e) => setAdding({ ...adding, kind: e.target.value })}>
            <option value="openai">OpenAI-compatible</option>
            <option value="anthropic">Anthropic</option>
            <option value="gemini">Gemini</option>
          </select>
          <button className="btn" disabled={!adding.name || !adding.base_url} onClick={async () => { await post("/api/providers", { ...adding, needs_key: true }); setAdding({ name: "", base_url: "", kind: "openai" }); onChanged(); }}>افزودن</button>
        </div>
      </div>
    </div>
  );
}

function LocalModels({ settings, downloads, onChanged }: Props) {
  const [data, setData] = useState<{ models: LocalModel[]; runtime: any } | null>(null);
  const [importing, setImporting] = useState<string | null>(null);
  const [paths, setPaths] = useState<Record<string, string>>({});
  const [importMsg, setImportMsg] = useState("");
  const load = () => get("/api/local-models").then(setData);
  useEffect(() => {
    load();
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, []);
  const ocr = settings.ocr;
  const save = async (patch: any) => {
    await put("/api/settings", patch);
    onChanged();
  };
  if (!data) return <div>…</div>;
  return (
    <div>
      <div className="card">
        <b>موتور llama.cpp</b>
        <div className="muted small" dir="ltr">{data.runtime.llama_server ? `llama-server: ${data.runtime.llama_server}` : "llama-server not found"}</div>
        <div className="row">
          {Object.entries<any>(data.runtime.servers).map(([k, s]) => (
            <span key={k} className={s.running ? "badge ok" : "badge"}>{k}: {s.running ? `running · ${s.model}` : "stopped"}
              {s.running && <button className="ghost tiny" onClick={() => post(`/api/runtime/${k}/stop`).then(load)}>■</button>}</span>
          ))}
        </div>
        <label className="field"><span>مسیر دستی llama-server (اختیاری)</span>
          <input dir="ltr" defaultValue={settings.runtime.llama_server_path} onBlur={(e) => save({ runtime: { llama_server_path: e.target.value } })} /></label>
        <label className="field"><span>آدرس دانلود مدل (Hugging Face یا میرور، مثلاً https://hf-mirror.com)</span>
          <input dir="ltr" defaultValue={settings.runtime.hf_endpoint} onBlur={(e) => save({ runtime: { hf_endpoint: e.target.value } })} /></label>
      </div>
      <table className="grid">
        <thead><tr><th>مدل</th><th>کار</th><th>حجم</th><th>رم</th><th>وضعیت</th><th /></tr></thead>
        <tbody>
          {data.models.map((m) => {
            const d = downloads[m.id];
            const pct = d && d.total ? Math.round((100 * d.received) / d.total) : null;
            return (
              <tr key={m.id}>
                <td><b>{m.name}</b>{m.default && <span className="badge ok">پیش‌فرض</span>}<div className="muted small" dir="ltr">{m.notes} · {m.license}</div></td>
                <td>{({ ocr: "OCR", embedding: "Embedding", rerank: "Reranker" } as any)[m.purpose]}</td>
                <td className="mono">{(m.size_mb / 1024).toFixed(1)} GB</td>
                <td className="mono">~{m.ram_gb} GB</td>
                <td>
                  {m.downloaded ? <span className="badge ok">دانلود شده</span> : m.downloading ? (
                    <div><div className="bar"><i style={{ width: `${pct ?? 0}%` }} /></div><span className="small mono">{pct ?? 0}%</span></div>
                  ) : <span className="badge">دانلود نشده</span>}
                  {d?.error && <div className="small err" dir="ltr">{d.error}</div>}
                </td>
                <td>
                  {!m.downloaded && !m.downloading && <button className="chip on" onClick={() => post(`/api/local-models/${m.id}/download`).then(load)}>دانلود</button>}
                  {!m.downloaded && !m.downloading && <button className="chip" onClick={() => { setImporting(importing === m.id ? null : m.id); setImportMsg(""); }}>فایل دارم</button>}
                  {importing === m.id && (
                    <div className="import-box">
                      {m.files.map((f) => (
                        <label key={f.filename} className="field"><span className="mono small">{f.filename}</span>
                          <input dir="ltr" placeholder="C:\\Users\\me\\Downloads\\…" value={paths[f.filename] || ""} onChange={(e) => setPaths({ ...paths, [f.filename]: e.target.value })} /></label>
                      ))}
                      <button className="btn small" onClick={async () => { try { const r = await post(`/api/local-models/${m.id}/import`, { paths }); setImportMsg(`✓ ${r.imported.length}`); load(); } catch (e: any) { setImportMsg(e.message); } }}>استفاده از این فایل‌ها</button>
                      <span className="small" dir="ltr">{importMsg}</span>
                    </div>
                  )}
                  {m.downloading && <button className="chip" onClick={() => post(`/api/local-models/${m.id}/cancel`)}>لغو</button>}
                  {m.downloaded && <button className="ghost tiny" onClick={async () => { if (confirm("حذف فایل‌های مدل؟")) { await del(`/api/local-models/${m.id}`); load(); } }}>🗑</button>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="card">
        <b>OCR</b>
        <div className="form-grid">
          <label className="field"><span>مدل OCR</span>
            <select value={ocr.model_id} onChange={(e) => save({ ocr: { model_id: e.target.value } })}>
              {data.models.filter((m) => m.purpose === "ocr").map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
              <option value="custom">مدل دلخواه (GGUF + mmproj)</option>
            </select></label>
          <label className="field"><span>DPI رندر صفحه (بیشتر = دقیق‌تر و کندتر)</span>
            <input type="number" dir="ltr" min={72} max={300} defaultValue={ocr.dpi} onBlur={(e) => save({ ocr: { dpi: +e.target.value } })} /></label>
          <label className="field"><span>تعداد هسته CPU (0 = خودکار)</span>
            <input type="number" dir="ltr" min={0} max={64} defaultValue={ocr.threads} onBlur={(e) => save({ ocr: { threads: +e.target.value } })} /></label>
          <label className="field"><span>آزاد کردن رم بعد از (ثانیه بی‌کاری)</span>
            <input type="number" dir="ltr" min={0} defaultValue={ocr.idle_unload_seconds} onBlur={(e) => save({ ocr: { idle_unload_seconds: +e.target.value } })} /></label>
          <label className="field"><span>حداکثر توکن خروجی هر صفحه</span>
            <input type="number" dir="ltr" defaultValue={ocr.max_tokens} onBlur={(e) => save({ ocr: { max_tokens: +e.target.value } })} /></label>
          <label className="field"><span>اندازه کانتکست</span>
            <input type="number" dir="ltr" defaultValue={ocr.ctx_size} onBlur={(e) => save({ ocr: { ctx_size: +e.target.value } })} /></label>
        </div>
        {ocr.model_id === "custom" && (
          <div className="form-grid">
            <label className="field"><span>مسیر فایل مدل GGUF</span><input dir="ltr" defaultValue={ocr.custom_model_path} onBlur={(e) => save({ ocr: { custom_model_path: e.target.value } })} /></label>
            <label className="field"><span>مسیر فایل mmproj</span><input dir="ltr" defaultValue={ocr.custom_mmproj_path} onBlur={(e) => save({ ocr: { custom_mmproj_path: e.target.value } })} /></label>
          </div>
        )}
        <label className="field"><span>پرامپت OCR دلخواه (خالی = پرامپت رسمی مدل)</span>
          <textarea dir="ltr" rows={2} defaultValue={ocr.custom_prompt} onBlur={(e) => save({ ocr: { custom_prompt: e.target.value } })} /></label>
      </div>
    </div>
  );
}

function Retrieval({ settings, providers, onChanged }: Props) {
  const save = async (patch: any) => {
    await put("/api/settings", patch);
    onChanged();
  };
  const e = settings.embedding, r = settings.reranker, c = settings.chunking, x = settings.extraction;
  return (
    <div className="form-stack">
      <div className="card">
        <b>Embedding</b>
        <div className="form-grid">
          <label className="field"><span>حالت</span>
            <select value={e.mode} onChange={(ev) => save({ embedding: { mode: ev.target.value } })}>
              <option value="local">محلی (BGE-M3 روی llama.cpp)</option>
              <option value="api">API</option>
              <option value="off">خاموش (فقط BM25)</option>
            </select></label>
          {e.mode === "api" && <>
            <label className="field"><span>سرویس</span>
              <select value={e.api_provider_id} onChange={(ev) => save({ embedding: { api_provider_id: ev.target.value } })}>
                {providers.filter((p) => p.kind !== "anthropic").map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select></label>
            <label className="field"><span>مدل embedding</span><input dir="ltr" defaultValue={e.api_model} onBlur={(ev) => save({ embedding: { api_model: ev.target.value } })} /></label>
          </>}
        </div>
        <p className="muted small">بعد از عوض کردن مدل embedding، در تب چانک‌ها «بردارسازی دوباره» را بزن.</p>
      </div>
      <div className="card">
        <b>Reranker</b>
        <div className="form-grid">
          <label className="field"><span>حالت</span>
            <select value={r.mode} onChange={(ev) => save({ reranker: { mode: ev.target.value } })}>
              <option value="local">محلی (BGE reranker v2 M3)</option>
              <option value="api">API (Jina/Cohere-compatible /rerank)</option>
              <option value="off">خاموش</option>
            </select></label>
          {r.mode === "api" && <>
            <label className="field"><span>آدرس پایه</span><input dir="ltr" defaultValue={r.api_base_url} onBlur={(ev) => save({ reranker: { api_base_url: ev.target.value } })} /></label>
            <label className="field"><span>مدل</span><input dir="ltr" defaultValue={r.api_model} onBlur={(ev) => save({ reranker: { api_model: ev.target.value } })} /></label>
            <label className="field"><span>کلید</span><input type="password" dir="ltr" onBlur={(ev) => ev.target.value && put("/api/reranker/key", { key: ev.target.value })} /></label>
          </>}
        </div>
      </div>
      <div className="card">
        <b>چانک‌بندی</b>
        <div className="form-grid">
          <label className="field"><span>اندازه هدف (کلمه)</span><input type="number" dir="ltr" defaultValue={c.target_words} onBlur={(ev) => save({ chunking: { target_words: +ev.target.value } })} /></label>
          <label className="field"><span>حداکثر اندازه (کلمه)</span><input type="number" dir="ltr" defaultValue={c.max_words} onBlur={(ev) => save({ chunking: { max_words: +ev.target.value } })} /></label>
          <label className="field"><span>هم‌پوشانی (تعداد پاراگراف)</span><input type="number" dir="ltr" min={0} max={3} defaultValue={c.overlap_units} onBlur={(ev) => save({ chunking: { overlap_units: +ev.target.value } })} /></label>
        </div>
        <p className="muted small">چانک‌ها از مرز تیترها عبور نمی‌کنند. بعد از تغییر، «ساخت دوباره چانک‌ها» را بزن.</p>
      </div>
      <div className="card">
        <b>استخراج متن</b>
        <div className="form-grid">
          <label className="field"><span>حداقل کاراکتر برای «لایه متن دارد»</span><input type="number" dir="ltr" defaultValue={x.min_chars_for_text_layer} onBlur={(ev) => save({ extraction: { min_chars_for_text_layer: +ev.target.value } })} /></label>
          <label className="field"><span>حذف سربرگ و پانویس صفحه</span><input type="checkbox" checked={x.drop_headers_footers} onChange={(ev) => save({ extraction: { drop_headers_footers: ev.target.checked } })} /></label>
        </div>
      </div>
    </div>
  );
}

function Prompts({ prompts, onChanged }: Props) {
  const [edit, setEdit] = useState<Partial<Prompt> | null>(null);
  return (
    <div>
      <p className="muted">متغیرها: <code>{"{selection}"}</code> متن انتخاب‌شده، <code>{"{title}"}</code> عنوان، <code>{"{page}"}</code> شماره صفحه، <code>{"{page_text}"}</code> متن صفحه، <code>{"{language}"}</code> زبان پاسخ.</p>
      <button className="btn primary" onClick={() => setEdit({ name: "", category: "general", template: "" })}>+ پرامپت تازه</button>
      {edit && (
        <div className="card">
          <div className="row"><input placeholder="نام" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
            <input placeholder="دسته" value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })} /></div>
          <textarea dir="auto" rows={5} value={edit.template} onChange={(e) => setEdit({ ...edit, template: e.target.value })} />
          <div className="row">
            <button className="btn primary" onClick={async () => { if (edit.id) await put(`/api/prompts/${edit.id}`, edit); else await post("/api/prompts", edit); setEdit(null); onChanged(); }}>ذخیره</button>
            <button className="btn" onClick={() => setEdit(null)}>لغو</button>
          </div>
        </div>
      )}
      <table className="grid">
        <tbody>
          {prompts.map((p) => (
            <tr key={p.id}>
              <td><b>{p.name}</b><div className="muted small">{p.category}{p.builtin ? " · آماده" : ""}</div></td>
              <td className="small" dir="ltr">{p.template}</td>
              <td><button className="ghost tiny" onClick={() => setEdit(p)}>✎</button><button className="ghost tiny" onClick={async () => { await del(`/api/prompts/${p.id}`); onChanged(); }}>🗑</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Usage() {
  const [rows, setRows] = useState<any[]>([]);
  useEffect(() => { get("/api/usage").then(setRows); }, []);
  return (
    <table className="grid">
      <thead><tr><th>سرویس</th><th>مدل</th><th>کار</th><th>فراخوانی</th><th>توکن ورودی</th><th>توکن خروجی</th></tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}><td>{r.provider}</td><td dir="ltr">{r.model}</td><td>{r.purpose}</td><td>{r.calls}</td><td className="mono">{r.input_tokens}{r.estimated ? "*" : ""}</td><td className="mono">{r.output_tokens}</td></tr>)}</tbody>
      <caption className="muted small">* تخمینی (سرویس عدد دقیق نداده)</caption>
    </table>
  );
}

function General({ settings, onChanged }: Props) {
  return (
    <div className="card">
      <label className="field"><span>زبان رابط</span>
        <select value={settings.ui.lang} onChange={async (e) => { await put("/api/settings", { ui: { lang: e.target.value } }); onChanged(); }}>
          <option value="fa">فارسی</option><option value="en">English</option>
        </select></label>
      <label className="field"><span>حداکثر توکن پاسخ چت</span>
        <input type="number" dir="ltr" defaultValue={settings.chat.max_tokens} onBlur={async (e) => { await put("/api/settings", { chat: { max_tokens: +e.target.value } }); onChanged(); }} /></label>
    </div>
  );
}
