import type { SyllabusDraft, TopicDetail, Warning } from "../../../api/core";
import { manuallyReviewable, warningKey } from "../../../api/syllabus";
import { readDraft } from "../entry/drafts";
import type { SyLabels } from "./labels";

export type Tab = "clo" | "weeks" | "assess" | "books";
export type SectionTarget = "course" | Tab;

export type WarningGroup = {
  id: string;
  keys: string[];
  reviewable: boolean;
  target: SectionTarget;
  sectionLabel: string;
  text: string;
};

export type NoticeGroup = {
  id: string;
  target: SectionTarget | null;
  sectionLabel: string;
  text: string;
};

export function sectionOfPath(
  path: string | undefined,
  S: SyLabels,
): { target: SectionTarget; label: string } {
  const p = (path || "").trim();
  if (p === "course" || p.startsWith("course.")) return { target: "course", label: S.courseInfo };
  if (p === "outcomes" || p.startsWith("outcomes.")) return { target: "clo", label: S.outcomes };
  if (p === "assessments" || p.startsWith("assessments."))
    return { target: "assess", label: S.assessments };
  if (p === "textbooks" || p.startsWith("textbooks.")) return { target: "books", label: S.textbooks };
  if (p === "weeks" || p.startsWith("weeks.")) return { target: "weeks", label: S.weeks };
  return { target: "weeks", label: S.weeks };
}

export function formatWeekPaths(
  paths: string[],
  weeks: SyllabusDraft["weeks"],
  S: SyLabels,
): string {
  const rows = paths.map((p) => /^weeks\.(\d+)$/.exec(p)?.[1]);
  if (!paths.length || !rows.every(Boolean)) return "";
  const nums = [...new Set(rows.map((r) => weeks[Number(r)]?.week ?? Number(r) + 1))].sort(
    (a, b) => a - b,
  );
  if (nums.length > 1 && nums.every((n, i) => !i || n === nums[i - 1] + 1)) {
    return S.weeksRange(`${nums[0]}–${nums[nums.length - 1]}`);
  }
  return S.weeksRange(nums.join(", "));
}

export function groupBlocking(
  blocking: Warning[],
  weeks: SyllabusDraft["weeks"],
  S: SyLabels,
): WarningGroup[] {
  const groups = new Map<
    string,
    {
      code: string;
      message: string;
      keys: string[];
      paths: string[];
      target: SectionTarget;
      sectionLabel: string;
      reviewable: boolean;
    }
  >();
  for (const w of blocking) {
    const { target, label } = sectionOfPath(w.path, S);
    const reviewable = manuallyReviewable.has(w.code);
    const key = reviewable ? `${w.code}:${target}` : `${w.code}:${target}:${w.message}`;
    const existing = groups.get(key) ?? {
      code: w.code,
      message: w.message,
      keys: [],
      paths: [],
      target,
      sectionLabel: label,
      reviewable,
    };
    existing.keys.push(warningKey(w));
    if (w.path) existing.paths.push(w.path);
    groups.set(key, existing);
  }
  return [...groups.values()].map((g) => {
    const weekWhere = formatWeekPaths(g.paths, weeks, S);
    const whereLabel = weekWhere || g.sectionLabel;
    let text = g.message;
    if (g.code === "missing_source") text = S.missingSourceMsg(whereLabel);
    else if (g.code === "ungrounded_field") text = S.ungroundedMsg(whereLabel);
    else if (weekWhere) text = `${weekWhere}: ${g.message}`;
    const keys = [...new Set(g.keys)];
    return {
      id: `${g.code}:${g.target}:${keys.join(",")}`,
      keys,
      reviewable: g.reviewable,
      target: g.target,
      sectionLabel: g.sectionLabel,
      text,
    };
  });
}

export function groupNotices(
  notices: Warning[],
  weeks: SyllabusDraft["weeks"],
  S: SyLabels,
): NoticeGroup[] {
  const groups = new Map<
    string,
    {
      code: string;
      message: string;
      paths: string[];
      target: SectionTarget | null;
      sectionLabel: string;
    }
  >();
  for (const w of notices) {
    const hasPath = Boolean((w.path || "").trim());
    const section = hasPath ? sectionOfPath(w.path, S) : null;
    const key = `${w.code}:${section?.target ?? "all"}:${w.message}`;
    const existing = groups.get(key) ?? {
      code: w.code,
      message: w.message,
      paths: [],
      target: section?.target ?? null,
      sectionLabel: section?.label ?? "",
    };
    if (hasPath && w.path) existing.paths.push(w.path);
    groups.set(key, existing);
  }
  return [...groups.values()].map((g) => {
    const weekWhere = formatWeekPaths(g.paths, weeks, S);
    const text = weekWhere ? `${weekWhere}: ${g.message}` : g.message;
    return {
      id: `${g.code}:${g.target ?? "all"}:${g.message}`,
      target: g.target,
      sectionLabel: g.sectionLabel,
      text,
    };
  });
}

/** Saved weeks may carry topic objects ({ title, origin, … }); keep one title per topic. */
export function normalizeDraft(d: SyllabusDraft): SyllabusDraft {
  return {
    ...d,
    weeks: d.weeks.map((w) => {
      const raw = w.topics as unknown[];
      const topics = raw.map((t) =>
        typeof t === "string" ? t : String((t as { title?: unknown })?.title ?? ""),
      );
      const details: TopicDetail[] = raw.map((t, j) => {
        const fromObj = t && typeof t === "object" ? (t as TopicDetail) : {};
        const d0 = w.topic_details?.[j] ?? {};
        const out: TopicDetail = { ...d0 };
        if (fromObj.origin && !out.origin) out.origin = fromObj.origin;
        if (fromObj.hidden && out.hidden === undefined) out.hidden = fromObj.hidden;
        if (fromObj.source_page != null && out.source_page == null)
          out.source_page = fromObj.source_page;
        return out;
      });
      return { ...w, topics, topic_details: details };
    }),
  };
}

/** Drop empty topics the learner added but never named, keeping topic_details aligned. */
export function cleanDraft(d: SyllabusDraft): SyllabusDraft {
  return {
    ...d,
    weeks: d.weeks.map((w) => {
      const keep = w.topics.map(
        (t, j) => Boolean(t.trim()) || w.topic_details?.[j]?.origin !== "user_custom",
      );
      return {
        ...w,
        topics: w.topics.filter((_, j) => keep[j]),
        topic_details: (w.topic_details ?? []).filter((_, j) => keep[j]),
      };
    }),
  };
}

/** The draft the uploader kept for review (see entry/drafts.ts), when the server has none yet. */
export function pendingDraft(courseId: string): SyllabusDraft | null {
  const draft = readDraft(courseId);
  if (!draft) return null;
  try {
    return normalizeDraft({ ...draft, warnings: draft.warnings ?? [] });
  } catch {
    return null;
  }
}

/** Module-level registry so navigating away and back keeps an in-flight roadmap build locked (#443). */
export const activeBuilds = new Map<string, Promise<void>>();
export const buildListeners = new Set<() => void>();
export const notifyBuilds = () => buildListeners.forEach((fn) => fn());
