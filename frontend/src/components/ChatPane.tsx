import { useEffect, useRef, useState } from "react";
import { del, get, put, streamPost } from "../lib/api";
import { t } from "../lib/i18n";
import type { Chunk, EngineAnswer, Prompt, Provider, Turn } from "../lib/types";
import { AnswerView, ENGINE_LABEL } from "./AnswerView";
import EngineSettings from "./EngineSettings";

type Props = {
  docIds: number[];
  page: number;
  settings: any;
  onSettings: (s: any) => void;
  providers: Provider[];
  prompts: Prompt[];
  injected: { text: string; selection: string; nonce: number } | null;
  onCite: (c: Chunk) => void;
};

const ENGINES = ["full", "hybrid", "contextual", "agentic"];

export default function ChatPane(p: Props) {
  const chatCfg = p.settings?.chat || {};
  const [providerId, setProviderId] = useState<string>(chatCfg.provider_id || "openai");
  const [model, setModel] = useState<string>(chatCfg.model || "");
  const [engines, setEngines] = useState<string[]>(p.settings?.rag?.enabled || ["hybrid"]);
  const [language, setLanguage] = useState("Persian");
  const [attachPage, setAttachPage] = useState(false);
  const [input, setInput] = useState("");
  const [selection, setSelection] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [convId, setConvId] = useState<number | null>(null);
  const [convs, setConvs] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [showPrompts, setShowPrompts] = useState(false);
  const [engineCfgOpen, setEngineCfgOpen] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const docKey = p.docIds.join(",");

  const provider = p.providers.find((x) => x.id === providerId);

  useEffect(() => {
    if (p.injected) {
      setInput(p.injected.text);
      setSelection(p.injected.selection);
    }
  }, [p.injected?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadConvs = async () => {
    if (p.docIds.length !== 1) return setConvs([]);
    setConvs(await get(`/api/conversations?doc_id=${p.docIds[0]}`));
  };
  useEffect(() => {
    setTurns([]);
    setConvId(null);
    loadConvs();
  }, [docKey]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  const persist = (patch: any) => {
    put("/api/settings", patch).then(p.onSettings).catch(() => undefined);
  };

  const openConv = async (id: number) => {
    const msgs = await get(`/api/conversations/${id}/messages`);
    const out: Turn[] = [];
    for (const m of msgs) {
      if (m.role === "user") out.push({ id: String(m.id), question: m.content, selection: m.meta.selection, answers: {}, engines: [] });
      else if (out.length) {
        const tr = out[out.length - 1];
        const eng = m.meta.engine || "none";
        tr.engines.push(eng);
        tr.answers[eng] = { engine: eng, text: m.content, reasoning: "", trace: m.meta.trace || [], sources: m.meta.sources || [], done: true, usage: (m.meta.usage || []).slice(-1)[0] };
      }
    }
    setTurns(out);
    setConvId(id);
  };

  const send = async () => {
    const q = input.trim();
    if (!q || busy) return;
    const turn: Turn = { id: String(Date.now()), question: q, selection, answers: {}, engines: [] };
    setTurns((ts) => [...ts, turn]);
    setInput("");
    setSelection("");
    setBusy(true);
    const ac = new AbortController();
    abort.current = ac;
    const update = (eng: string, f: (a: EngineAnswer) => EngineAnswer) =>
      setTurns((ts) => ts.map((x) => {
        if (x.id !== turn.id) return x;
        const cur = x.answers[eng] || { engine: eng, text: "", reasoning: "", trace: [], sources: [], done: false };
        const engines = x.engines.includes(eng) ? x.engines : [...x.engines, eng];
        return { ...x, engines, answers: { ...x.answers, [eng]: f(cur) } };
      }));
    try {
      await streamPost("/api/chat", {
        conv_id: convId, doc_ids: p.docIds, question: q, engines, provider_id: providerId, model,
        selection: turn.selection, page: p.page, language, attach_page_image: attachPage,
      }, (ev) => {
        if (ev.type === "conversation") {
          setConvId(ev.conv_id);
          for (const e of ev.engines) update(e, (a) => a);
          return;
        }
        const eng = ev.engine;
        if (!eng) return;
        if (ev.type === "trace") update(eng, (a) => ({ ...a, trace: [...a.trace, ev.step] }));
        else if (ev.type === "sources") update(eng, (a) => ({ ...a, sources: ev.chunks }));
        else if (ev.type === "text") update(eng, (a) => ({ ...a, text: a.text + ev.text }));
        else if (ev.type === "reasoning") update(eng, (a) => ({ ...a, reasoning: a.reasoning + ev.text }));
        else if (ev.type === "usage") update(eng, (a) => ({ ...a, usage: ev }));
        else if (ev.type === "done") update(eng, (a) => ({ ...a, done: true }));
        else if (ev.type === "error") update(eng, (a) => ({ ...a, done: true, error: ev.error }));
      }, ac.signal);
    } catch (e: any) {
      if (e?.name !== "AbortError") update("none", (a) => ({ ...a, done: true, error: String(e.message || e) }));
    } finally {
      setBusy(false);
      setTurns((ts) => ts.map((x) => x.id === turn.id ? { ...x, answers: Object.fromEntries(Object.entries(x.answers).map(([k, a]) => [k, { ...a, done: true }])) } : x));
      loadConvs();
    }
  };

  const toggleEngine = (e: string) => {
    const next = engines.includes(e) ? engines.filter((x) => x !== e) : [...engines, e];
    setEngines(next);
    persist({ rag: { enabled: next } });
  };

  return (
    <div className="pane chat-pane">
      <div className="pane-toolbar wrap">
        <select value={providerId} onChange={(e) => { setProviderId(e.target.value); setModel(""); persist({ chat: { provider_id: e.target.value } }); }} title={t("provider")}>
          {p.providers.filter((x) => x.enabled).map((x) => <option key={x.id} value={x.id}>{x.name}{x.needs_key && !x.has_key ? " (کلید ندارد)" : ""}</option>)}
        </select>
        <input className="model-input" dir="ltr" list="model-list" value={model} placeholder={t("model")}
          onChange={(e) => setModel(e.target.value)} onBlur={() => persist({ chat: { model } })} />
        <datalist id="model-list">{(provider?.models || []).map((m) => <option key={m} value={m} />)}</datalist>
        <button className="ghost" title="دریافت فهرست مدل‌ها" onClick={async () => { try { await get(`/api/providers/${providerId}/models`); p.onSettings(null); } catch (e: any) { alert(e.message); } }}>↻</button>
        <span className="spacer" />
        <select value={convId ?? ""} onChange={(e) => e.target.value ? openConv(Number(e.target.value)) : (setTurns([]), setConvId(null))}>
          <option value="">{t("newChat")}</option>
          {convs.map((c) => <option key={c.id} value={c.id}>{c.title.slice(0, 40)}</option>)}
        </select>
        {convId && <a className="ghost" href={`/api/conversations/${convId}/export.md`} download title="Export">⤓</a>}
        {convId && <button className="ghost" title={t("delete")} onClick={async () => { await del(`/api/conversations/${convId}`); setTurns([]); setConvId(null); loadConvs(); }}>🗑</button>}
      </div>
      <div className="pane-toolbar engines">
        <span className="muted">{t("engines")}:</span>
        {ENGINES.map((e) => (
          <span key={e} className="engine-pick">
            <label className={engines.includes(e) ? "chip on" : "chip"}>
              <input type="checkbox" checked={engines.includes(e)} onChange={() => toggleEngine(e)} /> {ENGINE_LABEL[e]()}
            </label>
            <button className="ghost tiny" onClick={() => setEngineCfgOpen(engineCfgOpen === e ? null : e)} title="تنظیمات">⚙</button>
          </span>
        ))}
      </div>
      {engineCfgOpen && <EngineSettings engine={engineCfgOpen} settings={p.settings} onSave={(s) => p.onSettings(s)} onClose={() => setEngineCfgOpen(null)} />}

      <div className="chat-scroll">
        {turns.length === 0 && (
          <div className="chat-empty muted">
            <p>از مقاله سؤال بپرس، یا از «{t("prompts")}» یک پرامپت آماده انتخاب کن.</p>
            <p>اگر چند روش بازیابی را تیک بزنی، جواب‌ها کنار هم می‌آیند تا مقایسه کنی.</p>
          </div>
        )}
        {turns.map((tr) => (
          <div key={tr.id} className="turn">
            <div className="q" dir="auto">
              {tr.selection && <blockquote dir="ltr">{tr.selection.slice(0, 300)}{tr.selection.length > 300 ? "…" : ""}</blockquote>}
              {tr.question}
            </div>
            <div className={`answers n${tr.engines.length}`}>
              {tr.engines.map((e) => tr.answers[e] && <AnswerView key={e} a={tr.answers[e]} onCite={p.onCite} />)}
            </div>
          </div>
        ))}
        <div ref={bottom} />
      </div>

      <div className="composer">
        {selection && (
          <div className="sel-chip" dir="ltr">
            <span>“{selection.slice(0, 120)}{selection.length > 120 ? "…" : ""}”</span>
            <button className="ghost tiny" onClick={() => setSelection("")}>×</button>
          </div>
        )}
        {showPrompts && (
          <div className="prompt-menu">
            {p.prompts.map((pr) => (
              <button key={pr.id} className="prompt-item" onClick={() => { setInput(pr.template); setShowPrompts(false); }}>
                <b>{pr.name}</b> <span className="muted">{pr.category}</span>
              </button>
            ))}
          </div>
        )}
        <textarea value={input} dir="auto" placeholder={t("ask")} rows={3}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <div className="composer-row">
          <button className="chip" onClick={() => setShowPrompts(!showPrompts)}>{t("prompts")} ▾</button>
          <select value={language} onChange={(e) => setLanguage(e.target.value)} title={t("language")}>
            <option value="Persian">فارسی</option>
            <option value="English">English</option>
          </select>
          <label className="toggle"><input type="checkbox" checked={attachPage} onChange={(e) => setAttachPage(e.target.checked)} /> {t("attachPage")}</label>
          <span className="spacer" />
          {busy ? <button className="btn" onClick={() => abort.current?.abort()}>{t("stop")}</button>
                : <button className="btn primary" onClick={send} disabled={!input.trim()}>{t("send")}</button>}
        </div>
      </div>
    </div>
  );
}
