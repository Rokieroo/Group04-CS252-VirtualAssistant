import { describe, expect, it } from "vitest";
import { docxText, readPages } from "./demoParser";

describe("readPages", () => {
  it("refuses a file with no text the way the server does", async () => {
    await expect(readPages(new File(["  \n"], "empty.txt"))).rejects.toMatchObject({ code: "scanned_pdf" });
  });

  it("splits pasted text on form feeds", async () => {
    expect(await readPages("Week 1: A\fWeek 2: B")).toEqual(["Week 1: A", "Week 2: B"]);
  });

  it("reads a deflated .docx: paragraphs become lines and table cells a | b", async () => {
    const xml =
      '<w:document><w:body><w:p><w:r><w:t>CS101 &amp; Labs</w:t></w:r></w:p>' +
      "<w:tbl><w:tr><w:tc><w:p><w:t>Week</w:t></w:p></w:tc><w:tc><w:p><w:t>Topic</w:t></w:p></w:tc></w:tr>" +
      "<w:tr><w:tc><w:p><w:t>1</w:t></w:p></w:tc><w:tc><w:p><w:t>Arrays</w:t></w:p></w:tc></w:tr></w:tbl>" +
      "</w:body></w:document>";
    const text = await docxText(await zip("word/document.xml", xml));
    expect(text).toContain("CS101 & Labs\n");
    expect(text).toMatch(/1\s*\|\s*Arrays/);
  });
});

/** A one-entry zip with a deflated entry, as Word writes it. */
async function zip(name: string, content: string): Promise<Blob> {
  const raw = new TextEncoder().encode(content);
  const data = new Uint8Array(
    await new Response(new Blob([raw]).stream().pipeThrough(new CompressionStream("deflate-raw"))).arrayBuffer(),
  );
  const file = new TextEncoder().encode(name);
  const header = (signature: number, size: number) => {
    const view = new DataView(new ArrayBuffer(size));
    view.setUint32(0, signature, true);
    return view;
  };
  const local = header(0x04034b50, 30);
  local.setUint16(8, 8, true);
  local.setUint32(18, data.length, true);
  local.setUint32(22, raw.length, true);
  local.setUint16(26, file.length, true);
  const central = header(0x02014b50, 46);
  central.setUint16(10, 8, true);
  central.setUint32(20, data.length, true);
  central.setUint32(24, raw.length, true);
  central.setUint16(28, file.length, true);
  central.setUint32(42, 0, true);
  const centralAt = 30 + file.length + data.length;
  const end = header(0x06054b50, 22);
  end.setUint16(8, 1, true);
  end.setUint16(10, 1, true);
  end.setUint32(12, 46 + file.length, true);
  end.setUint32(16, centralAt, true);
  return new Blob([local.buffer, file, data, central.buffer, file, end.buffer]);
}

it("rejects incomplete document directories with a readable format error (#640)", async () => {
  const file = await zip("word/document.xml", "Hello");
  await expect(docxText(file.slice(0, -10))).rejects.toMatchObject({ status: 415 });
});

it("rejects a directory that points outside the file (#640)", async () => {
  const bytes = await (await zip("word/document.xml", "Hello")).arrayBuffer();
  new DataView(bytes).setUint32(bytes.byteLength - 6, 0xffffff, true);
  await expect(docxText(new Blob([bytes]))).rejects.toMatchObject({ status: 415 });
});

it("limits decoded document size (#640)", async () => {
  const file = await zip("word/document.xml", "a".repeat(5 * 1024 * 1024 + 1));
  await expect(docxText(file)).rejects.toMatchObject({ status: 413, code: "document_too_large" });
});

it("reads a document with stray bytes after its directory, as the server does (#640)", async () => {
  const file = await zip("word/document.xml", "<w:p>Hello</w:p>");
  expect(await docxText(new Blob([file, "\n\n"]))).toContain("Hello");
});
