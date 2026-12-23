import { BackendError } from "./backend";

/** One string per page: form feeds split pasted text, PDFs keep their pages. */
export async function readPages(input: File | string): Promise<string[]> {
  if (typeof input === "string") return input.split("\f");
  const pages = /\.pdf$/i.test(input.name)
    ? await pdfPages(input)
    : /\.txt$/i.test(input.name)
      ? (await input.text()).split("\f")
      : (await docxText(input)).split("\f");
  // A scanned PDF has pages but no text layer; the full app refuses it the same way.
  if (!pages.some((p) => p.trim())) throw new BackendError(422, "scanned_pdf");
  return pages;
}

async function pdfPages(file: File): Promise<string[]> {
  // Loaded only when a PDF is chosen, so the preview bundle stays small.
  const [pdfjs, worker] = await Promise.all([
    import("pdfjs-dist"),
    import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
  ]);
  pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
  const doc = await pdfjs.getDocument({ data: await file.arrayBuffer() }).promise;
  const pages: string[] = [];
  for (let n = 1; n <= doc.numPages; n++) {
    const content = await (await doc.getPage(n)).getTextContent();
    pages.push(
      content.items
        .map((item) => ("str" in item ? item.str + (item.hasEOL ? "\n" : " ") : ""))
        .join(""),
    );
  }
  return pages;
}

/** word/document.xml of a .docx as text: paragraphs are lines, table cells "a | b". */
export async function docxText(file: Blob): Promise<string> {
  const xml = await unzipEntry(await file.arrayBuffer(), "word/document.xml");
  return xml
    .replace(/<w:tr[\s\S]*?<\/w:tr>/g, (row) =>
      row.replace(/<\/w:p>/g, " ").replace(/<\/w:tc>/g, " | ") + "\n",
    )
    .replace(/<w:br [^>]*w:type="page"[^>]*\/>/g, "\f")
    .replace(/<w:tab\/>/g, "\t")
    .replace(/<\/w:p>/g, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&(amp|lt|gt|quot|apos);/g, (_, e: string) =>
      ({ amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" })[e]!,
    );
}

/** Read one entry of a zip through its central directory (local headers may omit sizes). */
async function unzipEntry(buffer: ArrayBuffer, name: string): Promise<string> {
  const view = new DataView(buffer);
  let end = buffer.byteLength - 22;
  while (end >= 0 && view.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) throw new BackendError(415, "unsupported_type");
  let at = view.getUint32(end + 16, true);
  const decoder = new TextDecoder();
  for (let i = 0; i < view.getUint16(end + 10, true); i++) {
    const method = view.getUint16(at + 10, true);
    const size = view.getUint32(at + 20, true);
    const nameLength = view.getUint16(at + 28, true);
    const skip = nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
    const local = view.getUint32(at + 42, true);
    if (decoder.decode(new Uint8Array(buffer, at + 46, nameLength)) === name) {
      const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      const data = new Uint8Array(buffer, start, size);
      if (method === 0) return decoder.decode(data);
      const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
      return new Response(stream).text();
    }
    at += 46 + skip;
  }
  throw new BackendError(415, "unsupported_type");
}
