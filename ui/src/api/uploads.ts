import { BackendError, call } from "./backend";

/** Work on a stored file that its new version no longer has, as the server counts it (#626). */
type LostWork = {
  code?: string;
  answers?: number;
  removed_quotes?: number;
  review_cards?: number;
  notes?: number;
  stages?: string[];
};

/** Vercel takes about 4.5 MB per request, with the form around the file; other hosts take our 20 MB. */
const HOST_LIMIT = 4_400_000;

/**
 * A host's own "too large" reply has no CORS headers, so the browser reports it like a lost
 * connection. If Pathly still answers, the size of the file was the reason (#634).
 */
async function refusedForSize(e: unknown, form: FormData): Promise<boolean> {
  if (!(e instanceof BackendError) || e.status !== 0 || (form.get("file") as File).size < HOST_LIMIT) return false;
  return call("/health").then(() => true, () => false);
}

/**
 * POST /courses/{id}/sources, for every screen that uploads a file. When the new version of a
 * stored file would cost the learner work, the server stores nothing and says what; the learner
 * is asked, and only a yes replaces the file. A no throws, with a message to show.
 */
export async function postSource<T>(courseId: string, form: FormData, send: typeof call = call): Promise<T> {
  const post = async () => {
    try {
      return await send<T>(`/courses/${encodeURIComponent(courseId)}/sources`, { method: "POST", body: form });
    } catch (e) {
      throw (await refusedForSize(e, form)) ? new BackendError(413, "refused_size") : e;
    }
  };
  try {
    return await post();
  } catch (e) {
    const lost = e instanceof BackendError ? (e.detail as LostWork | undefined) : undefined;
    if (lost?.code !== "upload_loses_work") throw e;
    const vi = document.documentElement.lang === "vi";
    const name = (form.get("file") as File).name;
    if (!window.confirm(lossQuestion(name, lost, vi)))
      throw new Error(vi ? `Đã giữ bản cũ của ${name}.` : `Kept the old version of ${name}.`, { cause: e });
    form.append("confirm_loss", "true");
    return post();
  }
}

function lossQuestion(name: string, lost: LostWork, vi: boolean): string {
  const count = (n: number | undefined, one: string, many: string, viName: string) =>
    n ? [`${n} ${vi ? viName : n === 1 ? one : many}`] : [];
  const stages = (lost.stages ?? []).map((s) => `“${s}”`).join(", ");
  const parts = [
    ...count(lost.answers, "saved answer", "saved answers", "câu trả lời đã lưu"),
    ...count(lost.removed_quotes, "removed quote", "removed quotes", "trích dẫn bạn đã gỡ"),
    ...count(lost.review_cards, "review card", "review cards", "thẻ ôn tập"),
    ...count(lost.notes, "pin or note", "pins or notes", "ghim hoặc ghi chú"),
    ...(stages ? [vi ? `chỗ của tệp ở chặng ${stages}` : `its place on ${stages}`] : []),
  ].join(", ");
  return vi
    ? `Bản mới của ${name} không còn một số phần bạn đã làm. Nếu thay tệp, bạn sẽ mất: ${parts}. Vẫn thay?`
    : `The new version of ${name} no longer has some of what you worked on. Replacing it loses: ${parts}. Replace it anyway?`;
}
