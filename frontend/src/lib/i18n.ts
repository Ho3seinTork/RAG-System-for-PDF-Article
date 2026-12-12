const fa = {
  library: "کتابخانه",
  upload: "افزودن PDF",
  dropHere: "فایل PDF را اینجا رها کن",
  noDoc: "یک مقاله باز کن یا PDF را بکش و اینجا رها کن",
  pdf: "PDF",
  text: "متن استخراج‌شده",
  chunks: "چانک‌ها",
  chat: "گفتگو",
  settings: "تنظیمات",
  activity: "فعالیت",
  send: "بفرست",
  stop: "توقف",
  ask: "سؤالت را بنویس… (Enter برای ارسال، Shift+Enter خط جدید)",
  prompts: "پرامپت‌ها",
  newChat: "گفتگوی تازه",
  engines: "روش‌های بازیابی",
  noEngine: "بدون RAG",
  full: "کل مقاله",
  hybrid: "ترکیبی + ری‌رنکر",
  contextual: "کانتکستوال + بخش",
  agentic: "ایجنتیک",
  retrievalTrace: "روند بازیابی",
  sources: "منابع",
  ocrPage: "OCR این صفحه",
  ocrAll: "OCR همه صفحه‌ها",
  edit: "ویرایش",
  save: "ذخیره",
  cancel: "لغو",
  revert: "برگرداندن به استخراج",
  reindex: "ساخت دوباره چانک‌ها",
  reembed: "بردارسازی دوباره",
  genContexts: "تولید کانتکست چانک‌ها",
  testRetrieval: "آزمایش بازیابی",
  showChunks: "نمایش مرز چانک‌ها",
  sync: "همگام با PDF",
  explain: "توضیح بده",
  translate: "ترجمه کن",
  askAbout: "درباره‌اش بپرس",
  formula: "توضیح فرمول",
  copy: "کپی",
  model: "مدل",
  provider: "سرویس",
  language: "زبان پاسخ",
  attachPage: "تصویر صفحه هم فرستاده شود",
  methodText: "لایه متن",
  methodOcr: "OCR",
  methodNeedsOcr: "نیاز به OCR",
  methodPending: "در انتظار",
  edited: "ویرایش‌شده",
  delete: "حذف",
  rename: "تغییر نام",
};

export type Key = keyof typeof fa;

const en: Record<Key, string> = {
  library: "Library", upload: "Add PDF", dropHere: "Drop the PDF here", noDoc: "Open a paper, or drop a PDF here",
  pdf: "PDF", text: "Extracted text", chunks: "Chunks", chat: "Chat", settings: "Settings", activity: "Activity",
  send: "Send", stop: "Stop", ask: "Ask something… (Enter to send, Shift+Enter for a new line)", prompts: "Prompts",
  newChat: "New chat", engines: "Retrieval methods", noEngine: "No RAG", full: "Full paper", hybrid: "Hybrid + rerank",
  contextual: "Contextual + section", agentic: "Agentic", retrievalTrace: "Retrieval trace", sources: "Sources",
  ocrPage: "OCR this page", ocrAll: "OCR all pages", edit: "Edit", save: "Save", cancel: "Cancel", revert: "Revert to extraction",
  reindex: "Rebuild chunks", reembed: "Re-embed", genContexts: "Generate chunk contexts", testRetrieval: "Test retrieval",
  showChunks: "Show chunk boundaries", sync: "Sync with PDF", explain: "Explain", translate: "Translate", askAbout: "Ask about it",
  formula: "Explain formula", copy: "Copy", model: "Model", provider: "Provider", language: "Answer language",
  attachPage: "Also send the page image", methodText: "Text layer", methodOcr: "OCR", methodNeedsOcr: "Needs OCR",
  methodPending: "Pending", edited: "Edited", delete: "Delete", rename: "Rename",
};

let lang: "fa" | "en" = "fa";
export function setLang(l: "fa" | "en") {
  lang = l;
  document.documentElement.lang = l;
}
export function getLang() {
  return lang;
}
export function t(k: Key): string {
  return (lang === "fa" ? fa : en)[k] ?? k;
}
