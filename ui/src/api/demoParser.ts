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
  const task = pdfjs.getDocument({ data: await file.arrayBuffer() });
  try {
    const doc = await task.promise;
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
  } finally {
    await task.destroy();
  }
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

const MAX_DOCUMENT_BYTES = 5 * 1024 * 1024;

async function inflateDocument(data: Uint8Array<ArrayBuffer>): Promise<string> {
  const reader = new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let text = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) return text + decoder.decode();
      bytes += value.byteLength;
      if (bytes > MAX_DOCUMENT_BYTES) {
        await reader.cancel();
        throw new BackendError(413, "document_too_large");
      }
      text += decoder.decode(value, { stream: true });
    }
  } catch (error) {
    if (error instanceof BackendError) throw error;
    throw new BackendError(415, "unsupported_type");
  } finally {
    reader.releaseLock();
  }
}

/** Read one entry of a zip through its central directory (local headers may omit sizes). */
async function unzipEntry(buffer: ArrayBuffer, name: string): Promise<string> {
  const view = new DataView(buffer);
  const invalid = () => new BackendError(415, "unsupported_type");
  // The end record has 22 fixed bytes followed by at most 65535 comment bytes.
  const first = Math.max(0, buffer.byteLength - 22 - 65535);
  let end = buffer.byteLength - 22;
  while (end >= first) {
    if (view.getUint32(end, true) === 0x06054b50 && end + 22 + view.getUint16(end + 20, true) <= buffer.byteLength) break;
    end--;
  }
  if (end < first) throw invalid();
  const directory = view.getUint32(end + 16, true);
  const limit = directory + view.getUint32(end + 12, true);
  if (limit > end) throw invalid();
  let at = directory;
  const decoder = new TextDecoder();
  for (let i = 0; i < view.getUint16(end + 10, true); i++) {
    if (at + 46 > limit || view.getUint32(at, true) !== 0x02014b50) throw invalid();
    const method = view.getUint16(at + 10, true);
    const size = view.getUint32(at + 20, true);
    const nameLength = view.getUint16(at + 28, true);
    const skip = nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
    if (at + 46 + skip > limit) throw invalid();
    if (decoder.decode(new Uint8Array(buffer, at + 46, nameLength)) === name) {
      const local = view.getUint32(at + 42, true);
      if (local + 30 > directory || view.getUint32(local, true) !== 0x04034b50) throw invalid();
      if (view.getUint16(local + 8, true) !== method || (method !== 0 && method !== 8)) throw invalid();
      const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      if (start + size > directory) throw invalid();
      if (view.getUint32(at + 24, true) > MAX_DOCUMENT_BYTES || (method === 0 && size > MAX_DOCUMENT_BYTES))
        throw new BackendError(413, "document_too_large");
      const data = new Uint8Array(buffer, start, size);
      return method === 0 ? decoder.decode(data) : inflateDocument(data);
    }
    at += 46 + skip;
  }
  throw invalid();
}
