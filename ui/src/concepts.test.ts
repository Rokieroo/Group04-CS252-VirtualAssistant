import { describe, expect, it } from "vitest";
import { checkFile, createsCycle, MAX_UPLOAD_BYTES } from "./concepts";

describe("checkFile", () => {
  it("accepts a PDF up to 20 MB", () => {
    expect(checkFile({ name: "w1.pdf", size: MAX_UPLOAD_BYTES, type: "application/pdf" })).toBeNull();
  });
  it("accepts Word, slides, photos and plain-text (.txt) material (#114)", () => {
    for (const name of ["notes.docx", "week2.PPTX", "board.jpg", "board.jpeg", "board.png", "notes.txt", "README.TXT"])
      expect(checkFile({ name, size: 10, type: "" })).toBeNull();
  });
  it("rejects other formats including markdown (.md)", () => {
    for (const name of ["notes.md", "sheet.xlsx", "anim.gif", "pdf"])
      expect(checkFile({ name, size: 10, type: "application/pdf" })).toBe("not_pdf");
  });
  it("rejects files over 20 MB", () => {
    expect(checkFile({ name: "w1.pdf", size: MAX_UPLOAD_BYTES + 1, type: "application/pdf" })).toBe(
      "file_too_large",
    );
  });
});

describe("prerequisite cycles", () => {
  const edge = (parent_id: string, child_id: string) =>
    ({ parent_id, child_id, kind: "strict" as const, confidence: 1 });
  const edges = [edge("a", "b"), edge("b", "c")];
  it("detects direct, indirect and self cycles", () => {
    expect(createsCycle(edges, "b", "a")).toBe(true);
    expect(createsCycle(edges, "c", "a")).toBe(true);
    expect(createsCycle(edges, "a", "a")).toBe(true);
    expect(createsCycle(edges, "a", "c")).toBe(false);
  });
});
