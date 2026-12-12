import { describe, expect, it } from "vitest";
import { citationIds, pageBlocks, renderMarkdown } from "./markdown";

describe("citations", () => {
  it("collects unique ids in order", () => {
    expect(citationIds("a [C3] b [C12][C3] c")).toEqual([3, 12]);
  });
  it("renders chips and keeps math", () => {
    const html = renderMarkdown("Recall is $0.82$ [C4].", { citations: true });
    expect(html).toContain('<button class="cite" data-cid="4">C4</button>');
    expect(html).toContain("katex");
  });
  it("strips scripts from OCR html", () => {
    const html = renderMarkdown('<table><tr><td>1</td></tr></table><script>alert(1)</script><img src=x onerror="alert(1)">');
    expect(html).toContain("<table>");
    expect(html).not.toContain("<script");
    expect(html).not.toContain("onerror");
  });
});

describe("pageBlocks", () => {
  const md = "# Title\n\nBody text here.\n\nFooter 3";
  it("uses extraction boxes and drops headers/footers", () => {
    const boxes = [
      { cls: "heading", bbox: [0, 0, 1, 1], start: 0, end: 7 },
      { cls: "text", bbox: [0, 1, 1, 2], start: 9, end: 24 },
      { cls: "footer", bbox: [0, 2, 1, 3], start: 26, end: 34 },
    ];
    const b = pageBlocks(md, boxes, false);
    expect(b.map((x) => x.start)).toEqual([0, 9]);
    expect(b[1].text).toBe("Body text here.");
  });
  it("falls back to paragraphs for edited pages, with the same offsets as the backend", () => {
    const b = pageBlocks(md, [], true);
    expect(b.map((x) => [x.start, x.text])).toEqual([[0, "# Title"], [9, "Body text here."], [26, "Footer 3"]]);
  });
});
