// UI end-to-end check in a real Chromium: upload, extraction, OCR, chunks, retrieval test, chat, citations.
// Run: python scripts/e2e_server.py 8765 &  then  node frontend/e2e/ui.e2e.mjs <paper.pdf> <out-dir>
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const [, , pdfPath, outDir = "e2e-shots"] = process.argv;
const BASE = process.env.BASE_URL || "http://127.0.0.1:8765";
const exe = process.env.CHROME || ["/usr/bin/google-chrome", "/usr/bin/chromium", "C:/Program Files/Google/Chrome/Application/chrome.exe"].find((p) => fs.existsSync(p));
fs.mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const page = await browser.newPage({ viewport: { width: 1600, height: 950 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
const shot = (n) => page.screenshot({ path: path.join(outDir, `${n}.png`) });
const step = (m) => console.log("✓", m);

await page.goto(BASE);
await page.waitForSelector(".welcome");
await shot("01-welcome");
step("welcome screen");

await page.setInputFiles(".library input[type=file]", pdfPath);
await page.waitForSelector(".pdf-page canvas");
await page.waitForFunction(() => document.querySelectorAll(".tpage-body .blk").length > 3, null, { timeout: 30000 });
step("PDF rendered and text extracted");
await page.waitForFunction(() => [...document.querySelectorAll(".badge")].some((b) => b.textContent.includes("dots-ocr")), null, { timeout: 30000 });
step("scanned page went through local OCR");
await page.waitForTimeout(800);
await shot("02-three-panes");

// click a text block -> highlight on PDF
await page.locator(".tpage-body .blk.linked").nth(2).click();
await page.waitForSelector(".hl-box");
step("text block highlights its box on the PDF");

await page.getByText("نمایش مرز چانک‌ها").click();
await page.waitForSelector(".chunk-tag");
step("chunk boundaries shown");
await shot("03-chunk-boundaries");

// chunks tab + retrieval test
await page.locator(".mid-tabs .tab").nth(1).click();
await page.waitForSelector(".chunk-card");
await page.fill(".chunks-panel .card input[placeholder='سؤال یا کلیدواژه']", "hybrid recall held-out");
await page.getByRole("button", { name: "اجرا" }).click();
await page.waitForSelector(".chunks-panel .trace .stage-selected");
step("retrieval test shows bm25 / dense / fusion / rerank stages");
await shot("04-chunks-retrieval-test");
await page.locator(".mid-tabs .tab").nth(0).click();

// chat with two engines
await page.fill(".composer textarea", "What recall does the hybrid retriever reach?");
await page.keyboard.press("Enter");
await page.waitForFunction(() => document.querySelectorAll(".answer .cite").length >= 2, null, { timeout: 30000 });
await page.waitForFunction(() => !document.querySelector(".answer .dots"), null, { timeout: 30000 });
step("answers stream from two engines side by side with citations");
await page.locator(".answer .chip", { hasText: "روند بازیابی" }).first().click();
await page.waitForSelector(".answer .trace");
await page.locator(".answer .cite").first().click();
await page.waitForSelector(".hl-box");
await page.waitForSelector(".blk.hl");
step("citation click highlights the PDF and the text");
await shot("05-chat-trace-citation");

// selection menu
await page.evaluate(() => {
  const el = document.querySelectorAll(".tpage-body .blk p")[1];
  const r = document.createRange();
  r.selectNodeContents(el);
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(r);
  el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
});
await page.waitForSelector(".sel-menu");
await page.locator(".sel-menu button").nth(1).click();
await page.waitForSelector(".sel-chip");
step("selection menu sends the passage to the chat");

// settings
await page.getByText("⚙ تنظیمات").click();
await page.waitForSelector(".modal table.grid");
await shot("06-settings-providers");
await page.getByRole("button", { name: "مدل‌های محلی و OCR" }).click();
await page.waitForSelector(".modal .badge.ok");
await shot("07-settings-local-models");
await page.locator(".modal-head .ghost").click();

// activity drawer
await page.getByRole("button", { name: /فعالیت/ }).click();
await page.waitForSelector(".activity .job");
await shot("08-activity");
step("activity panel shows jobs and logs");

const real = errors.filter((e) => !/favicon|ResizeObserver/.test(e));
if (real.length) {
  console.error("browser errors:\n" + real.join("\n"));
  process.exitCode = 1;
}
await browser.close();
console.log(real.length ? "UI e2e finished with errors" : "UI e2e passed");
