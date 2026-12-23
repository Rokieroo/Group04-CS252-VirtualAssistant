export type Prereq = {
  parent_id: string;
  child_id: string;
  kind: "strict" | "soft";
  confidence: number;
};

export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
/** Lecture material the backend reads page by page (#114); the server checks content too. */
export const UPLOAD_TYPES = /\.(pdf|docx|pptx|jpe?g|png|txt)$/i;
export const UPLOAD_ACCEPT = ".pdf,.docx,.pptx,.jpg,.jpeg,.png,.txt";
export const ERRORS = {
  not_pdf: "Only PDF, Word (DOCX), PowerPoint (PPTX), photo (JPG/PNG) or plain-text (.txt) files are supported.",
  file_too_large: "This file is larger than 20 MB. Split or compress it first.",
  invalid_pdf: "This PDF is damaged or cannot be opened.",
  // Backend codes for any upload type (#49, #114): PDF, DOCX, PPTX, JPG/PNG and .txt.
  unsupported_type:
    "Only PDF, DOCX, PPTX, JPG/PNG photos and plain-text (.txt) files are supported.",
  invalid_file: "This file is damaged or has no readable text.",
  scanned_pdf:
    "No readable text in this file. You can paste the page content instead.",
  unreadable_pages:
    "Some pages or slides in this file have no readable text and cannot be used for questions.",
  concepts_unavailable:
    "The AI could not read this file right now (busy or out of daily quota). Try again later.",
  items_unavailable:
    "The AI could not write cited questions for this concept right now. Try again later.",
  upload_in_progress: "This file is already being uploaded. Wait for it to finish.",
  cycle: "This link would create a loop. Remove one link first.",
} as const;

/** Client-side check before any upload call; returns an error key or null. */
export function checkFile(file: {
  name: string;
  size: number;
  type: string;
}): "not_pdf" | "file_too_large" | null {
  if (!UPLOAD_TYPES.test(file.name)) return "not_pdf";
  if (file.size > MAX_UPLOAD_BYTES) return "file_too_large";
  return null;
}

/** True when adding parent → child would close a loop (child already reaches parent). */
export function createsCycle(
  prereqs: Prereq[],
  parentId: string,
  childId: string,
): boolean {
  const stack = [childId];
  const seen = new Set<string>();
  while (stack.length) {
    const id = stack.pop()!;
    if (id === parentId) return true;
    if (seen.has(id)) continue;
    seen.add(id);
    for (const p of prereqs) if (p.parent_id === id) stack.push(p.child_id);
  }
  return false;
}
