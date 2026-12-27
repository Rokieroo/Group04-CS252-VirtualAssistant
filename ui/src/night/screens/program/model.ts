/** Pure helpers for the programme roadmap: course states, tiers, prerequisites, labels. */
import type { ApiMaterialKind } from "../../../api/courses";
import type { ProgramCourse, ProgramEdge, ProgramMap, SourcePage } from "./programApi";

export type { ApiMaterialKind };

/** needs = no syllabus yet; ready = syllabus added, not mapped; built = has a roadmap. */
export type CourseState = "needs" | "ready" | "built";

/** Optional material kinds shown on a card (the backend stores them all as "material"). */
export type MatKind = "slides" | "book" | "exams";
export const MAT_KINDS: MatKind[] = ["slides", "book", "exams"];

/** What a course has, gathered from its sources and this session's uploads. */
export interface CourseMats {
  syllabus: string | null;
  syllabusMaterial?: string | null;
  files: { name: string; kind: MatKind | null }[];
}

export function foldName(name: string): string {
  return name.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[đĐ]/g, "d").toLowerCase();
}

export function isSyllabusName(name: string): boolean {
  return /syllab|outline|de[\s_.-]*cuong/.test(foldName(name));
}

const TO_API_MATERIAL_KIND: Record<MatKind | "other", ApiMaterialKind> = {
  slides: "slides",
  book: "textbook",
  exams: "past_exam",
  other: "other",
};

const FROM_API_MATERIAL_KIND: Record<ApiMaterialKind, MatKind | null> = {
  slides: "slides",
  textbook: "book",
  past_exam: "exams",
  other: null,
};

export function toApiMaterialKind(k: MatKind | "other" | null): ApiMaterialKind | undefined {
  return k ? TO_API_MATERIAL_KIND[k] : undefined;
}

export function fromApiMaterialKind(k?: string | null): MatKind | null | undefined {
  if (!k || !Object.hasOwn(FROM_API_MATERIAL_KIND, k)) return undefined;
  return FROM_API_MATERIAL_KIND[k as ApiMaterialKind];
}

export function courseState(c: Pick<ProgramCourse, "roadmap_id">, mats?: CourseMats | null): CourseState {
  if (c.roadmap_id) return "built";
  return mats?.syllabus ? "ready" : "needs";
}

/** Materials from GET /courses/{id}/sources: one row per file, not per page. */
export function matsFromSources(sources: SourcePage[], hints: Record<string, MatKind> = {}): CourseMats {
  const syllabus = sources.find((s) => s.kind === "syllabus")?.file_name ?? null;
  const byName = new Map<string, ApiMaterialKind | null | undefined>();
  for (const s of sources) {
    if (s.kind === "syllabus") continue;
    const prev = byName.get(s.file_name);
    if (!byName.has(s.file_name) || (!prev && s.material_kind)) {
      byName.set(s.file_name, s.material_kind);
    }
  }
  const files = [...byName.entries()].map(([name, apiKind]) => {
    const resolved = fromApiMaterialKind(apiKind);
    return {
      name,
      kind: resolved !== undefined ? resolved : (hints[name] ?? guessKind(name)),
      apiKind,
    };
  });
  const syllabusMaterial = syllabus
    ? null
    : (files.find((f) => f.kind === null && f.apiKind !== "other" && isSyllabusName(f.name))?.name ?? null);
  return {
    syllabus,
    syllabusMaterial,
    files: files.map(({ name, kind }) => ({ name, kind })),
  };
}

/** Kind of an optional material from its file name, or null when it can't tell. */
export function guessKind(name: string): MatKind | null {
  const folded = foldName(name);
  if (/(?<![a-z0-9])(?:exams?|midterm|final|quiz|past)(?![a-z0-9])|de[\s_.-]*(?:thi|kiem[\s_.-]*tra|on[\s_.-]*tap)|giua[\s_.-]*k[yi]|cuoi[\s_.-]*k[yi]/.test(folded))
    return "exams";
  if (/textbook|book|giao[\s_.-]*trinh|sach[\s_.-]*giao[\s_.-]*khoa|(?<![a-z0-9])sgk(?![a-z0-9])|handbook/.test(folded))
    return "book";
  if (/slide|lecture|deck|\.pptx?$|bai[\s_.-]*giang|(?:^|[\s_.-])(?:chapter|chuong|ch|lec)[\s_.-]*\d+/.test(folded))
    return "slides";
  return null;
}

/** A pattern for a whole course code in a file name: CS202 matches "CS 202" or "cs-202", never "CS2020". */
function codePattern(code: string): RegExp | null {
  const chars = code.toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (!chars) return null;
  const body = [...chars].join("[\\s_.-]?");
  // A code must not continue a longer run of the same kind: no letter before a leading letter,
  // no digit before a leading digit or after a trailing digit (a letter after it is fine: CS202syllabus).
  const before = /[A-Z]/.test(chars[0]) ? "(?<![A-Z0-9])" : "(?<![0-9])";
  const after = /[0-9]/.test(chars[chars.length - 1]) ? "(?![0-9])" : "(?![A-Z0-9])";
  return new RegExp(before + body + after);
}

/**
 * Which course a dropped file belongs to, by the complete course code in its name
 * (CS202_syllabus.pdf). The longest matching code wins; a tie between two courses is
 * ambiguous and returns undefined, so the file is reported instead of guessed.
 */
export function matchCourse<T extends Pick<ProgramCourse, "code">>(name: string, courses: T[]): T | undefined {
  const upper = name.toUpperCase();
  const hits = courses
    .map((c) => ({ c, len: c.code ? c.code.replace(/[^A-Za-z0-9]/g, "").length : 0, re: c.code ? codePattern(c.code) : null }))
    .filter((h) => h.re?.test(upper))
    .sort((a, b) => b.len - a.len);
  if (!hits.length) return undefined;
  if (hits.length > 1 && hits[1].len === hits[0].len) return undefined;
  return hits[0].c;
}

/**
 * Syllabus, which optional material, or "other" material a dropped file is. A file with no
 * hint in its name is the syllabus only when it can be one (PDF/DOCX/TXT) and the course has
 * none yet, so a stray CS202_notes.pdf never replaces a syllabus already added.
 */
export function dropKind(name: string, hasSyllabus = false): "syllabus" | MatKind | "other" {
  if (isSyllabusName(name)) return "syllabus";
  const kind = guessKind(name);
  if (kind) return kind;
  return !hasSyllabus && /\.(pdf|docx|txt)$/i.test(name) ? "syllabus" : "other";
}

export interface TierGroup {
  tier: number;
  label: string;
  courses: ProgramCourse[];
}

const EN_TIERS: Record<string, string> = { foundation: "Nền tảng", core: "Cốt lõi", advanced: "Chuyên sâu" };

/** Courses grouped by tier, lowest first; tiers with no course are left out. */
export function groupByTier(map: Pick<ProgramMap, "tiers" | "courses">, vi = false): TierGroup[] {
  // Translate default English tier names when the UI language is Vietnamese.
  const labels = new Map(map.tiers.map((t) => [t.tier, (vi && EN_TIERS[t.label.trim().toLowerCase()]) || t.label]));
  const tiers = [...new Set(map.courses.map((c) => c.tier || 1))].sort((a, b) => a - b);
  return tiers.map((tier) => ({
    tier,
    label: labels.get(tier) ?? defaultTierLabel(tier, vi),
    courses: map.courses.filter((c) => (c.tier || 1) === tier),
  }));
}

export function defaultTierLabel(tier: number, vi: boolean) {
  const en = ["Foundation", "Core", "Advanced"];
  const vn = ["Nền tảng", "Cốt lõi", "Chuyên sâu"];
  return (vi ? vn : en)[tier - 1] ?? (vi ? `Mức ${tier}` : `Tier ${tier}`);
}

/** Edges into `courseId` (its prerequisites), with the parent course when known. */
export function prereqsOf(courseId: string, map: Pick<ProgramMap, "courses" | "edges">) {
  return map.edges
    .filter((e) => e.child_course_id === courseId)
    .map((e) => ({ edge: e, course: map.courses.find((c) => c.id === e.parent_course_id) }))
    .filter((p): p is { edge: ProgramEdge; course: ProgramCourse } => Boolean(p.course));
}

const DONE = new Set(["verified_passed", "self_marked"]);
/** The prerequisite courses still to finish before a locked course opens. */
export function blockers(course: ProgramCourse, map: Pick<ProgramMap, "courses" | "edges">): ProgramCourse[] {
  if (course.status !== "locked") return [];
  const pre = prereqsOf(course.id, map).map((p) => p.course);
  const open = pre.filter((c) => !DONE.has(c.status));
  return open.length ? open : pre;
}

/** Courses that may become a prerequisite of `courseId` without a direct duplicate or self-loop. */
export function prereqCandidates(courseId: string, map: Pick<ProgramMap, "courses" | "edges">) {
  const have = new Set(prereqsOf(courseId, map).map((p) => p.course.id));
  return map.courses.filter((c) => c.id !== courseId && !have.has(c.id));
}

export const courseName = (c: Pick<ProgramCourse, "code" | "title">) => c.code || c.title;

/** UI strings for the active language. */
export function labels(vi: boolean, k12 = false) {
  return vi
    ? {
        crumb: "Lộ trình của bạn",
        kicker: "Lộ trình chương trình",
        title: "Lộ trình của bạn",
        sub: (n: number) => `${n} môn học. Thêm tài liệu cho từng môn để Pathly dựng lộ trình.`,
        ready: (a: number, n: number) => `${a}/${n} môn sẵn sàng`,
        mapped: (n: number) => `${n} môn đã dựng`,
        progress: "Tiến độ chương trình",
        tier: (t: number, label: string) => `Tầng ${t} · ${label}`,
        state: { needs: "Cần tài liệu", ready: "Đã có đề cương", built: "Đã dựng" } as Record<CourseState, string>,
        legend: { built: "Đã dựng lộ trình", ready: "Sẵn sàng dựng", needs: k12 ? "Cần tài liệu" : "Cần đề cương" },
        legendHint: "Các môn của bạn là đồ thị phía sau trang này. Rê chuột lên thẻ để thấy node của môn.",
        dropTitle: "Thả nhiều tệp cùng lúc",
        dropHint: k12 ? "Ghép theo mã môn trong tên tệp, ví dụ TOAN11_ontap.pdf" : "Ghép theo mã môn trong tên tệp, ví dụ CS202_decuong.pdf",
        choose: "Chọn tệp",
        syllabus: "Đề cương",
        neededToBuild: "cần để dựng",
        notYet: "Chưa có trong tệp chương trình",
        mat: { slides: "Slide bài giảng", book: "Giáo trình", exams: "Đề thi cũ" } as Record<MatKind, string>,
        optional: "Không bắt buộc · nguồn và bài tập tốt hơn",
        other: "Tệp khác",
        add: "Thêm",
        replace: "Thay",
        addSyllabus: "Thêm đề cương",
        open: "Mở lộ trình",
        build: "Dựng lộ trình",
        addFirst: "Thêm đề cương trước",
        review: "Xem lại đề cương",
        noPre: "Không có môn tiên quyết",
        after: "Học sau",
        locked: (names: string) => `Đang khoá · học ${names} trước`,
        done: (p: number) => `${p}% hoàn thành`,
        suggest: "Gợi ý môn tiên quyết",
        editLinks: "Sửa môn tiên quyết",
        doneEditing: "Xong",
        addPre: "Thêm môn tiên quyết",
        removePre: (name: string) => `Bỏ ${name} khỏi môn tiên quyết`,
        pick: "Chọn môn",
        empty: "Chưa có môn nào",
        emptyBody: "Tải lên chương trình học hoặc đề cương để Pathly xếp các môn theo tầng.",
        upload: "Tải tài liệu lên",
        retry: "Thử lại",
        upNext: "Học tiếp",
      }
    : {
        crumb: "Your roadmap",
        kicker: "Your roadmap · programme",
        title: "Your roadmap",
        sub: (n: number) => `${n} course${n === 1 ? "" : "s"}. Give each one its materials and Pathly maps it.`,
        ready: (a: number, n: number) => `${a} of ${n} ready`,
        mapped: (n: number) => `${n} mapped`,
        progress: "Programme progress",
        tier: (t: number, label: string) => `Tier ${t} · ${label}`,
        state: { needs: "Needs materials", ready: "Syllabus added", built: "Mapped" } as Record<CourseState, string>,
        legend: { built: "Roadmap built", ready: "Ready to build", needs: "Needs a syllabus" },
        legendHint: "Your courses are the graph behind this page. Hover a card to find its node.",
        dropTitle: "Drop several files at once",
        dropHint: "Matched by course code in the file name, like CS202_syllabus.pdf",
        choose: "Choose files",
        syllabus: "Syllabus",
        neededToBuild: "needed to build",
        notYet: "Not in the curriculum file",
        mat: { slides: "Lecture slides", book: "Textbook", exams: "Past exams" } as Record<MatKind, string>,
        optional: "Optional · better sources and exercises",
        other: "Other files",
        add: "Add",
        replace: "Replace",
        addSyllabus: "Add syllabus",
        open: "Open roadmap",
        build: "Build roadmap",
        addFirst: "Add a syllabus first",
        review: "Review syllabus",
        noPre: "No course prerequisites",
        after: "After",
        locked: (names: string) => `Locked · take ${names} first`,
        done: (p: number) => `${p}% done`,
        suggest: "Suggest prerequisites",
        editLinks: "Edit prerequisites",
        doneEditing: "Done",
        addPre: "Add a prerequisite",
        removePre: (name: string) => `Remove ${name} as a prerequisite`,
        pick: "Choose a course",
        empty: "No courses yet",
        emptyBody: "Upload a curriculum or a syllabus and Pathly lays your courses out by tier.",
        upload: "Upload materials",
        retry: "Try again",
        upNext: "Up next",
      };
}
export type Labels = ReturnType<typeof labels>;
