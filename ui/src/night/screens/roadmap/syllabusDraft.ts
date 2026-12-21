import { resolveRoadmapWeeks } from "../../../api/assessmentWeek";
import { call } from "../../../api/backend";
import { liveCoreService, type SyllabusDraft, type TopicDetail, type Warning } from "../../../api/core";
import { manuallyReviewable, warningKey } from "../../../api/syllabus";
import type { Roadmap } from "../../../api/types";
import { latestRoadmap } from "../../data/AppData";
import { generateRoadmap } from "../../data/generate";
import type { EdgeLike } from "../../graph/data";
import { readDraft } from "../entry/drafts";
import type { SyLabels } from "./labels";

export type Tab = "clo" | "weeks" | "assess" | "books";
export type SectionTarget = "course" | Tab;

export type WarningGroup = {
  id: string;
  code: string;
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

const PATH_SECTIONS: ReadonlyArray<[string, SectionTarget, (S: SyLabels) => string]> = [
  ["course", "course", (S) => S.courseInfo],
  ["outcomes", "clo", (S) => S.outcomes],
  ["assessments", "assess", (S) => S.assessments],
  ["textbooks", "books", (S) => S.textbooks],
  ["weeks", "weeks", (S) => S.weeks],
];

export function trySectionOfPath(
  path: string | undefined,
  S: SyLabels,
): { target: SectionTarget; label: string } | null {
  const p = (path || "").trim();
  if (!p) return null;
  for (const [prefix, target, label] of PATH_SECTIONS) {
    if (p === prefix || p.startsWith(`${prefix}.`)) {
      return { target, label: label(S) };
    }
  }
  return null;
}

export function sectionOfPath(
  path: string | undefined,
  S: SyLabels,
): { target: SectionTarget; label: string } {
  return trySectionOfPath(path, S) ?? { target: "weeks", label: S.weeks };
}

const COURSE_FIELD_LABELS: Record<string, (S: SyLabels) => string> = {
  code: (S) => S.courseCode,
  title: (S) => S.courseTitle,
  credits: (S) => S.credits,
  term_start: (S) => S.termStart,
  term_end: (S) => S.termEnd,
  language: (S) => S.language,
};

export function formatCourseFields(paths: string[], S: SyLabels): string {
  const names: string[] = [];
  for (const p of paths) {
    const field = /^course\.([a-z_]+)$/.exec(p.trim())?.[1];
    const label = field ? COURSE_FIELD_LABELS[field]?.(S) : undefined;
    if (label && !names.includes(label)) names.push(label);
  }
  return names.join(", ");
}

export function formatWeekPaths(
  paths: string[],
  weeks: SyllabusDraft["weeks"],
  S: SyLabels,
): string {
  const rows = paths.map((p) => /^weeks\.(\d+)(?:\.|$)/.exec(p)?.[1]);
  if (!paths.length || !rows.every(Boolean)) return "";
  const nums = [...new Set(rows.map((r) => weeks[Number(r)]?.week ?? Number(r) + 1))].sort(
    (a, b) => a - b,
  );
  if (nums.length === 1) return `${S.week} ${nums[0]}`;
  if (nums.length > 1 && nums.every((n, i) => !i || n === nums[i - 1] + 1)) {
    return S.weeksRange(`${nums[0]}–${nums[nums.length - 1]}`);
  }
  return S.weeksRange(nums.join(", "));
}

function remapIndexedPath(
  path: string | undefined,
  prefix: string,
  removedIndex: number,
): string | null | undefined {
  if (!path) return path;
  const escaped = prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`^${escaped}\\.(\\d+)((?:\\..+)?)$`).exec(path);
  if (!match) return path;
  const idx = Number(match[1]);
  if (idx === removedIndex) return null;
  if (idx > removedIndex) return `${prefix}.${idx - 1}${match[2]}`;
  return path;
}

/** Drop unverified_field warnings for a deleted item and re-index later siblings. */
export function pruneWarningsAt(
  draft: SyllabusDraft,
  prefix: string,
  removedIndex: number,
): Pick<SyllabusDraft, "warnings" | "reviewed_warnings"> {
  const warnings = draft.warnings.flatMap((w) => {
    if (w.code !== "unverified_field") return [w];
    const nextPath = remapIndexedPath(w.path, prefix, removedIndex);
    if (nextPath === null) return [];
    return nextPath === w.path ? [w] : [{ ...w, path: nextPath }];
  });
  const sep = "unverified_field:";
  const reviewed_warnings = draft.reviewed_warnings?.flatMap((key) => {
    if (!key.startsWith(sep)) return [key];
    const nextPath = remapIndexedPath(key.slice(sep.length), prefix, removedIndex);
    if (nextPath === null) return [];
    return [`${sep}${nextPath}`];
  });
  return reviewed_warnings !== undefined ? { warnings, reviewed_warnings } : { warnings };
}

type RawWarningBucket<TTarget extends SectionTarget | null> = {
  code: string;
  message: string;
  keys: string[];
  paths: string[];
  target: TTarget;
  sectionLabel: string;
  reviewable: boolean;
};

function groupWarningsBySection<TTarget extends SectionTarget | null>(
  items: Warning[],
  resolveSection: (path: string | undefined) => { target: TTarget; label: string },
  options: { collapseReviewable: boolean },
): RawWarningBucket<TTarget>[] {
  const groups = new Map<string, RawWarningBucket<TTarget>>();
  for (const w of items) {
    const { target, label } = resolveSection(w.path);
    const reviewable = options.collapseReviewable && manuallyReviewable.has(w.code);
    const targetKey = target ?? "all";
    // A value kept for review shows its own closest page text, so it is never merged.
    const key =
      w.code === "unverified_field"
        ? `${w.code}:${w.path}`
        : reviewable
          ? `${w.code}:${targetKey}`
          : `${w.code}:${targetKey}:${w.message}`;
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
    if ((w.path || "").trim()) existing.paths.push(w.path!);
    groups.set(key, existing);
  }
  return [...groups.values()];
}

export function groupBlocking(
  blocking: Warning[],
  weeks: SyllabusDraft["weeks"],
  S: SyLabels,
): WarningGroup[] {
  return groupWarningsBySection(
    blocking,
    (path) => sectionOfPath(path, S),
    { collapseReviewable: true },
  ).map((g) => {
    const weekWhere = formatWeekPaths(g.paths, weeks, S);
    const courseFields = g.target === "course" ? formatCourseFields(g.paths, S) : "";
    const whereLabel = weekWhere || (courseFields ? `${g.sectionLabel} (${courseFields})` : g.sectionLabel);
    let text = g.message;
    if (g.code === "missing_source") text = S.missingSourceMsg(whereLabel);
    else if (g.code === "ungrounded_field") text = S.ungroundedMsg(whereLabel);
    else if (g.code === "unverified_field")
      text = S.unverifiedMsg(whereLabel, g.message.match(/"(.*)"/)?.[1] ?? "");
    else if (weekWhere) text = `${weekWhere}: ${g.message}`;
    const keys = [...new Set(g.keys)];
    return {
      id: `${g.code}:${g.target}:${keys.join(",")}`,
      code: g.code,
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
  return groupWarningsBySection<SectionTarget | null>(
    notices,
    (path) => trySectionOfPath(path, S) ?? { target: null, label: "" },
    { collapseReviewable: false },
  ).map((g) => {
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

/** Order weeks ascending and merge duplicate week numbers, keeping topics, sources, origin and hidden state. */
export function sortAndMergeWeeks(
  weeks: SyllabusDraft["weeks"],
  moved?: Map<string, string>,
): SyllabusDraft["weeks"] {
  const ordered = weeks
    .map((w, idx) => ({ w, idx }))
    .sort((a, b) => {
      const ka = Number.isFinite(a.w.week) ? a.w.week : Number.POSITIVE_INFINITY;
      const kb = Number.isFinite(b.w.week) ? b.w.week : Number.POSITIVE_INFINITY;
      return ka - kb || a.idx - b.idx;
    });

  const merged: SyllabusDraft["weeks"] = [];
  for (const { w, idx } of ordered) {
    const details: TopicDetail[] = w.topics.map((_, j) => {
      const d = w.topic_details?.[j] ?? {};
      return d.source_page == null && w.source_page != null ? { ...d, source_page: w.source_page } : { ...d };
    });
    const prev = merged[merged.length - 1];
    if (prev && Number.isInteger(w.week) && prev.week === w.week) {
      const nextTopics = [...prev.topics];
      const nextDetails: TopicDetail[] = [
        ...(prev.topic_details ?? prev.topics.map((): TopicDetail => ({}))),
      ];
      const at = merged.length - 1;
      moved?.set(`weeks.${idx}`, `weeks.${at}`);
      w.topics.forEach((title, j) => {
        const d = details[j];
        const norm = title.trim().toLocaleLowerCase();
        const dupIdx = norm ? nextTopics.findIndex((t) => t.trim().toLocaleLowerCase() === norm) : -1;
        moved?.set(`weeks.${idx}.topics.${j}`, `weeks.${at}.topics.${dupIdx >= 0 ? dupIdx : nextTopics.length}`);
        if (dupIdx >= 0) {
          const cur: TopicDetail = nextDetails[dupIdx] ?? {};
          nextDetails[dupIdx] = {
            ...cur,
            origin: cur.origin === "user_custom" && d.origin !== "user_custom" ? d.origin : cur.origin,
            source_page: cur.source_page ?? d.source_page,
            hidden: Boolean(cur.hidden && d.hidden) || undefined,
          };
        } else {
          nextTopics.push(title);
          nextDetails.push(d);
        }
      });
      const readings =
        prev.readings || w.readings
          ? [...new Set([...(prev.readings ?? []), ...(w.readings ?? [])])]
          : undefined;
      const estimated =
        prev.estimated === undefined && w.estimated === undefined
          ? undefined
          : Boolean(prev.estimated && w.estimated);
      merged[merged.length - 1] = {
        ...prev,
        topics: nextTopics,
        topic_details: nextDetails,
        source_page: prev.source_page ?? w.source_page,
        ...(readings ? { readings } : {}),
        ...(estimated !== undefined ? { estimated } : {}),
      };
    } else {
      moved?.set(`weeks.${idx}`, `weeks.${merged.length}`);
      merged.push({
        ...w,
        topics: [...w.topics],
        topic_details: details,
        ...(w.readings ? { readings: [...w.readings] } : {}),
      });
    }
  }
  return merged;
}

/**
 * Sort a draft's weeks and keep every "check this value" warning, and the learner's "reviewed"
 * ticks, on the row they were about.
 */
export function sortDraftWeeks(
  draft: SyllabusDraft,
): Pick<SyllabusDraft, "weeks" | "warnings" | "reviewed_warnings"> {
  const moved = new Map<string, string>();
  const weeks = sortAndMergeWeeks(draft.weeks, moved);
  const follow = (path: string): string => {
    const m = /^(weeks\.\d+)(\.topics\.\d+)?(.*)$/.exec(path);
    if (!m) return path;
    const topic = m[2] ? moved.get(m[1] + m[2]) : undefined;
    return topic ? topic + m[3] : (moved.get(m[1]) ?? m[1]) + (m[2] ?? "") + m[3];
  };
  const sep = "unverified_field:";
  return {
    weeks,
    warnings: draft.warnings.map((w) =>
      w.code === "unverified_field" && w.path ? { ...w, path: follow(w.path) } : w,
    ),
    ...(draft.reviewed_warnings && {
      reviewed_warnings: draft.reviewed_warnings.map((k) =>
        k.startsWith(sep) ? sep + follow(k.slice(sep.length)) : k,
      ),
    }),
  };
}

/** Drop empty user-added topics (or any blank topic in free-topic AI-draft mode), keeping topic_details aligned. */
export function cleanDraft(d: SyllabusDraft, freeTopics = false): SyllabusDraft {
  return {
    ...d,
    weeks: d.weeks.map((w) => {
      const keep = w.topics.map(
        (t, j) =>
          Boolean(t.trim()) || (!freeTopics && w.topic_details?.[j]?.origin !== "user_custom"),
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

export type CommitRoadmapResult =
  | { ok: true; nodes: Roadmap["nodes"]; edges: EdgeLike[] }
  | { ok: false; error: unknown; roadmaps: Roadmap[] | null };

/**
 * Generate and save a course roadmap from a confirmed syllabus.
 * On a failed POST that may still have committed (lost reply), checks GET /roadmaps before
 * reporting failure so a retry never creates a duplicate roadmap. Returns null if the session ended.
 */
export async function commitSyllabusRoadmap(
  draftId: string,
  courseId: string,
  roadmapsPath: string,
  isCurrentSession: () => boolean,
): Promise<CommitRoadmapResult | null> {
  let committed = false;
  let built: { nodes: Roadmap["nodes"]; edges: EdgeLike[] } | null = null;
  try {
    const { roadmap: generated, edgesRead } = await generateRoadmap(draftId, courseId);
    committed = true;
    built = generated;
    // save() deletes every stored edge missing from its list: only with the edges actually read.
    if (edgesRead) built = await liveCoreService.save(generated);
  } catch (error) {
    // Once committed, the roadmap exists: a failed edge re-sync is not a failed build.
    if (!committed) {
      const list = await call<Roadmap[]>(roadmapsPath).catch(() => null);
      if (!isCurrentSession()) return null;
      if (!list?.length) return { ok: false, error, roadmaps: list };
      const latest = latestRoadmap(list);
      if (latest) {
        const edges = await call<EdgeLike[]>(`/roadmaps/${encodeURIComponent(latest.id)}/edges`).catch(() => []);
        if (!isCurrentSession()) return null;
        built = { nodes: resolveRoadmapWeeks(latest.nodes), edges };
      }
    }
  }
  if (!isCurrentSession()) return null;
  return { ok: true, nodes: built?.nodes ?? [], edges: built?.edges ?? [] };
}

/** Module-level registry so navigating away and back keeps an in-flight roadmap build locked (#443). */
export const activeBuilds = new Map<string, Promise<void>>();
export const buildListeners = new Set<() => void>();
export const notifyBuilds = () => buildListeners.forEach((fn) => fn());
