export type Box = { page: number; bbox: number[] | null; start?: number; end?: number };

export type Doc = {
  id: number;
  title: string;
  filename: string;
  page_count: number;
  status: string;
  added_at: number;
  chunk_count?: number;
  pages_done?: number;
};

export type PageBox = { cls: string; bbox: number[]; start: number; end: number };

export type Page = {
  doc_id: number;
  page_no: number;
  width: number;
  height: number;
  method: string;
  markdown: string;
  edited: number;
  boxes: PageBox[];
  ocr_raw: string;
};

export type Chunk = {
  id: number;
  doc_id: number;
  ord: number;
  page_start: number;
  page_end: number;
  section: string;
  text: string;
  context: string;
  boxes: Box[];
  words: number;
  has_embedding?: number;
  has_ctx_embedding?: number;
  scores?: Record<string, number>;
};

export type Provider = {
  id: string;
  name: string;
  kind: "openai" | "anthropic" | "gemini";
  base_url: string;
  needs_key: boolean;
  enabled: boolean;
  models: string[];
  has_key: boolean;
  custom?: boolean;
};

export type TraceItem = { chunk_id: number; doc_id: number; where: string; preview: string; [k: string]: unknown };
export type TraceStep = { stage: string; message: string; step?: number; thought?: string; args?: Record<string, unknown>; items?: TraceItem[] };

export type EngineAnswer = {
  engine: string;
  text: string;
  reasoning: string;
  trace: TraceStep[];
  sources: Chunk[];
  usage?: { input: number; output: number; estimated?: boolean };
  error?: string;
  done: boolean;
  seconds?: number;
};

export type Turn = {
  id: string;
  question: string;
  selection?: string;
  answers: Record<string, EngineAnswer>;
  engines: string[];
};

export type Job = {
  id: number;
  kind: string;
  doc_id: number | null;
  title: string;
  status: string;
  done: number;
  total: number;
  step: string;
  error: string;
};

export type BusEvent = { id: number; ts: number; kind: string; message: string; [k: string]: any };

export type Highlight = { docId: number; boxes: Box[]; label?: string; nonce: number };

export type LocalModel = {
  id: string;
  name: string;
  purpose: "ocr" | "embedding" | "rerank";
  size_mb: number;
  ram_gb: number;
  license: string;
  notes: string;
  default: boolean;
  downloaded: boolean;
  downloading: boolean;
  files: { repo: string; filename: string; size_mb: number; exists: boolean }[];
};

export type Prompt = { id: number; name: string; category: string; template: string; builtin: number };
