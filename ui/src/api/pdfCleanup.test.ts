// @vitest-environment node
import { expect, it, vi } from "vitest";
import { readPages } from "./demoParser";

it("releases the PDF document after a page read fails (#640)", async () => {
  const destroy = vi.fn();
  vi.doMock("pdfjs-dist", () => ({
    GlobalWorkerOptions: {},
    getDocument: () => ({ destroy, promise: Promise.resolve({
      numPages: 1, getPage: async () => { throw new Error("Page failed"); },
    }) }),
  }));
  try {
    await expect(readPages(new File(["example"], "example.pdf"))).rejects.toThrow("Page failed");
    expect(destroy).toHaveBeenCalledOnce();
  } finally {
    vi.doUnmock("pdfjs-dist");
  }
});
