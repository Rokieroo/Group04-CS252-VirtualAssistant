/**
 * Schedule row classification and calendar-bound rules for syllabus validation.
 *
 * Mirrors ``src/app/syllabus/rows.py`` so client-side draft validation and
 * server-side syllabus grounding enforce the exact same rules.
 */

const EXAM_WORDS = new Set(
  "midterm midterms mid term final finals written in class exam exams examination test quiz milestone kiểm tra thi giữa cuối kì kỳ học năm đánh giá hk hk1 hk2 gk1 gk2 ck1 ck2 i ii 1 2 3 4 the and".split(
    " ",
  ),
);
const EXAM_ANCHORS = [
  "midterm",
  "midterms",
  "finals",
  "exam",
  "exams",
  "examination",
  "test",
  "quiz",
  "kiểm",
  "thi",
];
const REVIEW_ANCHORS = ["review", "revision", "recap", "ôn"];
const REVIEW_WORDS = new Set([
  ...EXAM_WORDS,
  ...REVIEW_ANCHORS,
  "tập",
  "q",
  "a",
  "session",
  "course",
]);
// A chapter taught over several weeks heads each of them ("Chương 2. …", "Chapter 3: Trees").
const CHAPTER =
  /^(?:chương|chapter|unit|phần|part|module|chủ\s*đề|chuyên\s*đề)\s+(?:\d+[\p{L}\p{N}.-]*|[ivx]+)(?![\p{L}\p{N}_])/iu;
// A recurring activity row ("Case study", "Case studies", "Case study 1").
const RECURRING_ACTIVITY =
  /^\s*case\s+stud(?:y|ies)(?:\s+(?:\d+[\p{L}\p{N}.-]*|[ivx]+))?[.:;]?\s*$/iu;

function extractTitleWords(title: string): Set<string> {
  return new Set(
    title
      .normalize("NFC")
      .replace(/\([^)]*\)/g, " ")
      .toLocaleLowerCase()
      .match(/[\p{L}\p{N}_]+/gu) ?? [],
  );
}

function matchesRowVocab(
  words: Set<string>,
  allowed: Set<string>,
  anchors: readonly string[],
): boolean {
  return (
    words.size > 0 &&
    [...words].every((word) => allowed.has(word)) &&
    anchors.some((anchor) => words.has(anchor))
  );
}

/** A row that only names an exam ("Midterm Exam", "Kiểm tra giữa kì I"). */
export function isExamTitle(title: string): boolean {
  return matchesRowVocab(extractTitleWords(title), EXAM_WORDS, EXAM_ANCHORS);
}

/** A row that only names a review session ("Review", "Ôn tập giữa kỳ"). */
export function isReviewTitle(title: string): boolean {
  return matchesRowVocab(extractTitleWords(title), REVIEW_WORDS, REVIEW_ANCHORS);
}

/** A chapter or module heading ("Chương 2. …", "Chapter 3: Trees", "Chủ đề 11A"). */
export function isChapterHeading(title: string): boolean {
  return CHAPTER.test(title.normalize("NFC").trim());
}

/** A schedule row allowed to recur across weeks without triggering duplicate_topic. */
export function repeatsByDesign(title: string): boolean {
  if (isChapterHeading(title)) return true;
  const stripped = title.normalize("NFC").replace(/\([^)]*\)/g, " ").trim();
  if (RECURRING_ACTIVITY.test(stripped)) return true;
  const words = extractTitleWords(title);
  return (
    matchesRowVocab(words, EXAM_WORDS, EXAM_ANCHORS) ||
    matchesRowVocab(words, REVIEW_WORDS, REVIEW_ANCHORS)
  );
}

/** True when a week has at least one non-empty topic and every topic only names an exam. */
export function isExamOnlyWeek(topics: readonly string[]): boolean {
  const nonEmpty = topics.filter((t) => t.trim().length > 0);
  return nonEmpty.length > 0 && nonEmpty.every(isExamTitle);
}

export type ScheduleWeekLike = {
  week: number;
  topics: readonly string[];
  estimated?: boolean;
};

/**
 * Maximum calendar week for checking assessment due weeks, or 0 if unbounded.
 *
 * Estimated chapter weeks represent study order, not calendar weeks. An isolated
 * dated exam row among estimated chapters (e.g. "Tuần 9: Thi giữa kỳ") does not
 * turn a chapter list into a calendar schedule. Once a syllabus has at least one
 * dated teaching week, all dated weeks — including exam weeks — bound the schedule.
 */
export function calendarWeekBound(weeks: readonly ScheduleWeekLike[]): number {
  const dated = weeks.filter((w) => !w.estimated && Number.isFinite(w.week));
  const hasDatedTeaching = dated.some((w) => !isExamOnlyWeek(w.topics));
  if (!hasDatedTeaching) return 0;
  return Math.max(0, ...dated.map((w) => w.week));
}
