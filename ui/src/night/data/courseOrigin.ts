/** Marks a course whose outline AI wrote, wherever the course is named, until a real syllabus replaces it (#588). */
export const aiDraftLabel = (origin: string | null | undefined, vi: boolean): string | null =>
  origin === "ai_draft" ? (vi ? "AI soạn, chưa kiểm chứng" : "AI draft, unverified") : null;
