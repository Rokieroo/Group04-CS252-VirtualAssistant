/** A middle dot can be part of the title itself. Only strip the course's own code. */
export function courseTitle({ code, title }: { code?: string | null; title: string }): string {
  const dot = title.indexOf("·");
  if (!code || dot < 0 || title.slice(0, dot).trim() !== code) return title;
  return title.slice(dot + 1).trimStart() || title;
}
