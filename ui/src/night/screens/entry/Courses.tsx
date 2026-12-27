import { courseTitle } from "../../data/courseTitle";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { call, errorMessage } from "../../../api/backend";
import { fetchDueReviews } from "../../../api/reviews";
import type { Roadmap, RoadmapNode } from "../../../api/types";
import { latestRoadmap, useApp, type Course } from "../../data/AppData";
import { aiDraftLabel } from "../../data/courseOrigin";
import { ProgramDataContext } from "../program/programData";
import { useAsync } from "../../data/useAsync";
import { href, navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Bar, Button, Empty, More, Skeleton, useToast } from "../../ui/kit";
import { bindSession } from "./pipeline";
import "./preview";
import "./entry.css";

type Activity = { title: string; minutes: number; reason: string; kind: "review" | "study"; node_id?: string | null };
type Day = { day: string; total_minutes: number; free_minutes: number; items: Activity[]; deferred: Activity[] };

/** Off: the bar repeated links that are already on the page (#674). */
const SHOW_GETTING_STARTED_GUIDE = false;
const GUIDE_KEY = "pathly.night.guide.hidden";
// Hidden courses stay in this browser until the API can hide or delete a course (backend gap #427).
const HIDDEN_KEY = "pathly.night.hiddenCourses";
const readJSON = <T,>(key: string, fallback: T): T => {
  try {
    const v = localStorage.getItem(key);
    return v ? (JSON.parse(v) as T) : fallback;
  } catch {
    return fallback;
  }
};
const writeJSON = (key: string, v: unknown) => {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* storage blocked: lasts for this page */
  }
};

const DONE = new Set(["done", "self_marked", "verified_passed"]);
/** Midterm/Final sit at `resolved_week` (pathly-v1, #408); `week` is only the fallback. */
const milestoneWeek = (n: Pick<RoadmapNode, "week" | "resolved_week">) => n.resolved_week ?? n.week ?? null;
const shortDate = (iso: string, vi: boolean) => new Date(iso).toLocaleDateString(vi ? "vi-VN" : "en-GB", { day: "numeric", month: "short" });

function labels(vi: boolean) {
  return {
    title: (name: string) => {
      const h = new Date().getHours();
      const part = vi ? (h < 12 ? "Chào buổi sáng" : h < 18 ? "Chào buổi chiều" : "Chào buổi tối") : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
      return name ? `${part}, ${name}` : part;
    },
    recap: vi ? "Tổng kết tuần" : "Weekly recap",
    today: vi ? "Hôm nay" : "Today",
    nothingDue: vi ? "Không có chặng nào hôm nay." : "Nothing due today.",
    cards: (n: number) => (vi ? `${n} thẻ` : `${n} card${n === 1 ? "" : "s"}`),
    week: (n: number) => (vi ? `Tuần ${n}` : `Week ${n}`),
    min: vi ? "phút" : "min",
    later: vi ? "để sau" : "later",
    guide: vi ? "Bắt đầu" : "Getting started",
    of: (a: number, b: number) => (vi ? `${a} / ${b}` : `${a} of ${b}`),
    steps: vi ? ["Tải đề cương lên", "Xem bản đồ", "Đặt giờ rảnh", "Học một chặng"] : ["Upload a syllabus", "Check the map", "Set free time", "Study a stage"],
    hide: vi ? "Ẩn" : "Hide",
    courses: vi ? "Môn học của bạn" : "Your courses",
    open: vi ? "Mở lộ trình" : "Open roadmap",
    options: vi ? "Tuỳ chọn môn học" : "Course options",
    next: vi ? "Tiếp theo" : "Next",
    allDone: vi ? "Đã xong mọi chặng" : "Every stage done",
    lockedRest: vi ? "Các chặng còn lại đang khoá" : "The remaining stages are locked",
    noRoadmap: vi ? "Chưa có lộ trình" : "No roadmap yet",
    newCourse: vi ? "Môn mới" : "New course",
    newSub: vi ? "Đề cương hoặc chương trình học" : "Syllabus or curriculum",
    hidden: (n: number) => (vi ? `${n} môn đã ẩn` : `${n} hidden course${n === 1 ? "" : "s"}`),
    unhide: vi ? "Hiện lại" : "Show",
    hiddenToast: vi ? "Đã ẩn môn học." : "Course hidden.",
    retry: vi ? "Thử lại" : "Retry",
    empty: vi ? "Tải đề cương đầu tiên" : "Upload your first syllabus",
    emptySub: vi ? "Pathly dựng bản đồ mọi khái niệm và lộ trình từng tuần." : "Pathly maps every concept and builds a week-by-week path.",
  };
}
type Labels = ReturnType<typeof labels>;

/** A course's latest roadmap (null: none yet), or why it could not be read. */
type CourseRoadmap = { roadmap: Roadmap | null } | { error: string };
const readLatest = (courseId: string) =>
  call<Roadmap[]>(`/courses/${encodeURIComponent(courseId)}/roadmaps`).then(latestRoadmap);

/** Each course's latest roadmap, read once for the course cards and the Today card. */
async function courseRoadmaps(ids: string[]): Promise<Map<string, CourseRoadmap>> {
  const out = new Map<string, CourseRoadmap>();
  await Promise.all(
    ids.map(async (id) => {
      try {
        out.set(id, { roadmap: await readLatest(id) });
      } catch (e) {
        out.set(id, { error: errorMessage(e) });
      }
    }),
  );
  return out;
}

/**
 * The course whose latest roadmap holds each of `nodeIds`. /today lists stages from every course,
 * but the stage page looks the node up in the selected course's roadmap. null when no course has it.
 */
async function stageCourses(
  nodeIds: string[],
  current: { courseId?: string; roadmap?: Roadmap | null },
  courses: Course[],
  /** Roadmaps the page already read (or failed to read); only missing ones are read. */
  known?: Map<string, CourseRoadmap>,
): Promise<Record<string, string | null>> {
  const out: Record<string, string | null> = {};
  const rest: string[] = [];
  for (const id of nodeIds) {
    if (current.courseId && current.roadmap?.nodes.some((n) => n.id === id)) out[id] = current.courseId;
    else rest.push(id);
  }
  if (rest.length) {
    const others = courses.filter((c) => c.id !== current.courseId);
    const lists = await Promise.all(
      others.map((c) => {
        if (known?.has(c.id)) {
          const have = known.get(c.id)!;
          return "roadmap" in have
            ? Promise.resolve({ id: c.id, nodes: new Set((have.roadmap?.nodes ?? []).map((n) => n.id)) })
            : Promise.resolve(null);
        }
        return readLatest(c.id)
          .then((roadmap) => ({ id: c.id, nodes: new Set((roadmap?.nodes ?? []).map((n) => n.id)) }))
          .catch(() => null);
      }),
    );
    for (const id of rest) out[id] = lists.find((l) => l?.nodes.has(id))?.id ?? null;
  }
  return out;
}

/**
 * A stage link that opens in its own course: a new tab (Ctrl/Cmd/Shift-click) reads `?course=`
 * at start-up instead of the course stored for this browser.
 */
function stageHref(nodeId: string, owner: string | null | undefined) {
  if (!owner) return href("stage", nodeId);
  const u = new URL(location.href);
  u.searchParams.set("course", owner);
  return `${u.pathname}${u.search}${href("stage", nodeId)}`;
}

/** Today card (#336): stages due, review cards due, upcoming milestones. */
export function TodayCard({ L, vi, milestones, roadmaps }: { L: Labels; vi: boolean; milestones: RoadmapNode[]; roadmaps?: Map<string, CourseRoadmap> }) {
  const { course, roadmap, courses, setCourseId, liveSession } = useApp();
  const day = useAsync(() => call<Day>("/today"), []);
  const due = useAsync(() => fetchDueReviews(50), []);
  const stages = day.data ? [...(day.data.items ?? []), ...(day.data.deferred ?? [])].filter((a) => a.kind === "study" && a.node_id).slice(0, 3) : [];
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  // Each stage's own course, looked up ahead so a plain click opens it at once and a link
  // opened in a new tab carries it.
  const stageIds = stages.map((a) => a.node_id!);
  const idsKey = stageIds.join("\u0000");
  // Waits for the page's roadmaps instead of reading every course again; a click before then
  // looks its stage up on its own.
  const owners = useAsync(
    roadmaps
      ? () => (stageIds.length ? stageCourses(stageIds, { courseId: course?.id, roadmap }, courses ?? [], roadmaps) : Promise.resolve({} as Record<string, string | null>))
      : null,
    [idsKey, course?.id, roadmap, courses, roadmaps],
  );
  const ownerOf = (id: string) => (!owners.loading && owners.data && id in owners.data ? owners.data[id] : undefined);
  const reviewMinutes = Math.max(1, Math.round((due.data?.length ?? 0) * 1));
  const loading = day.loading || due.loading;
  const empty = !stages.length && !due.data?.length && !milestones.length;
  return (
    <section className="card today" aria-label={L.today}>
      <div className="kicker">{L.today}</div>
      {day.error && (
        <Alert tone="red" action={<Button sm onClick={day.reload}>{L.retry}</Button>}>
          {day.error}
        </Alert>
      )}
      {due.error && (
        <Alert tone="red" action={<Button sm onClick={due.reload}>{L.retry}</Button>}>
          {due.error}
        </Alert>
      )}
      {loading ? (
        <Skeleton height={28} />
      ) : empty ? (
        <div className="today-item faint">{L.nothingDue}</div>
      ) : (
        <>
          {stages.map((a) => (
            <a
              key={a.node_id!}
              className="today-item"
              href={stageHref(a.node_id!, ownerOf(a.node_id!))}
              onClick={(e) => {
                // A new tab or window follows the link, which names the owner course once known.
                if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                const id = a.node_id!;
                // Select the stage's own course first, or the stage page searches the wrong roadmap.
                const go = (owner: string | null) => {
                  if (owner && owner !== course?.id) setCourseId(owner);
                  navigate("stage", id);
                };
                const known = ownerOf(id);
                // Only a known owner takes the fast path; an unresolved one (a failed lookup) is looked up again.
                if (known) return go(known);
                // Still looking: drop the answer once the learner has left this screen or the
                // session has changed, so it never pulls them back or selects a stale course.
                const started = liveSession();
                const guard = bindSession(() => alive.current && liveSession() === started);
                void stageCourses([id], { courseId: course?.id, roadmap }, courses ?? []).then((found) => {
                  if (guard.ok()) go(found[id] ?? null);
                });
              }}
            >
              <i className="dot st-available" style={{ background: "var(--c)" }} aria-hidden="true" />
              <span className="wiki en-ellipsis">{a.title}</span>
              <span className="faint">
                {a.minutes} {L.min}
                {/* Without free time nothing is planned, and the list is simply what comes next. */}
                {day.data!.free_minutes > 0 && day.data!.deferred?.includes(a) ? ` · ${L.later}` : ""}
              </span>
            </a>
          ))}
          {Boolean(due.data?.length) && (
            <a className="today-item" href={href("review")}>
              <i className="dot" style={{ background: "var(--amber)" }} aria-hidden="true" />
              <span>{L.cards(due.data!.length)}</span>
              <span className="faint">
                ~{reviewMinutes} {L.min}
              </span>
            </a>
          )}
          {/* The next two deadlines; the roadmap lists the rest. */}
          {milestones.slice(0, 2).map((m) => (
            <div key={m.id} className="today-item">
              <i className="dot today-due" aria-hidden="true" />
              <span className="en-ellipsis">{m.title}</span>
              <span className="faint">{m.due_at ? shortDate(m.due_at, vi) : milestoneWeek(m) ? L.week(milestoneWeek(m)!) : ""}</span>
            </div>
          ))}
        </>
      )}
    </section>
  );
}

/**
 * Course progress as the backend reports it (GET /program-map `progress_pct`). Without it, the
 * same rule from the roadmap: every canonical stage (topics and milestones, not the learner's
 * own topics) counts.
 */
function localProgress(nodes: RoadmapNode[]) {
  const canonical = nodes.filter((n) => n.origin !== "user_custom");
  if (!canonical.length) return 0;
  return (100 * canonical.filter((n) => DONE.has(n.status ?? "")).length) / canonical.length;
}

type CardRoadmap = { loading: boolean; data?: Roadmap | null; error?: string | null; reload: () => void };

function CourseCard({ course, L, onHide, progress, rm }: { course: Course; L: Labels; onHide: () => void; progress?: number; rm: CardRoadmap }) {
  const { setCourseId, vi } = useApp();
  const nodes = rm.data?.nodes ?? [];
  const pct = rm.data ? Math.round(progress ?? localProgress(nodes)) : 0;
  const isOpen = (n: RoadmapNode) => !DONE.has(n.status ?? "") && n.status !== "locked";
  const stagesLeft = nodes.filter((n) => (n.type === "topic" || n.type === "milestone") && !DONE.has(n.status ?? ""));
  const next = stagesLeft.find((n) => n.type === "topic" && isOpen(n)) ?? stagesLeft.find(isOpen);
  const open = () => {
    setCourseId(course.id);
    navigate("roadmap");
  };
  const code = course.code || (course.level === "k12" ? "K-12" : vi ? "MÔN HỌC" : "COURSE");
  const title = courseTitle(course);
  const draftLabel = aiDraftLabel(course.origin, vi);
  return (
    <div className="card hover course-card en-course">
      <div className="row between" style={{ flexWrap: "nowrap" }}>
        <span className="code">
          {code}
          {draftLabel && ` · ${draftLabel}`}
        </span>
        <More label={`${L.options}: ${course.title}`} items={[{ label: L.hide, run: onHide }]} />
      </div>
      <h2>
        <button type="button" className="en-open" onClick={open}>
          {title}
        </button>
      </h2>
      {rm.loading ? (
        <Skeleton height={36} />
      ) : rm.error ? (
        <Alert tone="red" action={<Button sm onClick={rm.reload}>{L.retry}</Button>}>
          {rm.error}
        </Alert>
      ) : (
        <>
          <Bar value={pct / 100} label={title} />
          <div className="row between" style={{ fontSize: 13, flexWrap: "nowrap" }}>
            <span className="muted en-ellipsis">{!rm.data ? L.noRoadmap : next ? `${L.next}: ${next.title}` : stagesLeft.length ? L.lockedRest : L.allDone}</span>
            <span className="mono" style={{ fontSize: 12 }}>
              {pct}%
            </span>
          </div>
        </>
      )}
    </div>
  );
}

/** Courses home (#336): Today card, getting-started guide, course list. */
export default function Courses() {
  const app = useApp();
  const vi = app.vi;
  const L = labels(vi);
  const toast = useToast();
  useCrumb([L.courses]);
  const [guideHidden, setGuideHidden] = useState(() => readJSON(GUIDE_KEY, false));
  const [hidden, setHidden] = useState<string[]>(() => readJSON(HIDDEN_KEY, []));
  const [showHidden, setShowHidden] = useState(false);
  useEffect(() => {
    setGuideHidden(readJSON(GUIDE_KEY, false));
    setHidden(readJSON(HIDDEN_KEY, []));
    setShowHidden(false);
  }, [app.session]);
  // Only the guide needs the free time.
  const avail = useAsync(SHOW_GETTING_STARTED_GUIDE ? () => call<unknown[]>("/availability").catch(() => [] as unknown[]) : null, []);
  // Canonical course progress (#323): completed canonical stages over all of them, counted
  // before the gate overlay. Reloaded with the course list.
  const programme = useContext(ProgramDataContext);
  const standalone = useAsync(
    programme ? null : () => call<{ courses?: { id: string; progress_pct?: number | null }[] }>("/program-map"),
    [programme === null, app.courses],
  );
  const progressCourses = programme ? programme.map?.courses : standalone.data?.courses;
  const progress = useMemo(
    () => new Map((progressCourses ?? []).flatMap((c) => typeof c.progress_pct === "number" ? [[c.id, c.progress_pct] as const] : [])),
    [progressCourses],
  );

  // Every other course's latest roadmap, once; the course in focus already has app.roadmap.
  const others = (app.courses ?? []).map((c) => c.id).filter((id) => id !== app.course?.id);
  const roadmaps = useAsync(() => courseRoadmaps(others), [others.join("\u0000")]);
  // Only a read that covers today's courses (not the one before the list arrived) is handed on.
  const shared = roadmaps.data && others.every((id) => roadmaps.data!.has(id)) ? roadmaps.data : undefined;
  const cardRoadmap = (id: string): CardRoadmap => {
    if (id === app.course?.id)
      return {
        loading: app.roadmap === undefined,
        data: app.roadmap,
        error: app.roadmap === null ? app.roadmapError : null,
        reload: () => void app.reloadRoadmap(),
      };
    const got = roadmaps.data?.get(id);
    return {
      loading: roadmaps.loading || !got,
      data: got && "roadmap" in got ? got.roadmap : undefined,
      error: roadmaps.error ?? (got && "error" in got ? got.error : null),
      reload: roadmaps.reload,
    };
  };

  const roadmap = app.roadmap ?? null;
  const milestones = (roadmap?.nodes ?? [])
    .filter((n) => n.type === "milestone" && (!n.due_at || new Date(n.due_at).getTime() >= Date.now() - 864e5))
    .sort((a, b) => (a.due_at ?? "9").localeCompare(b.due_at ?? "9") || (milestoneWeek(a) ?? 99) - (milestoneWeek(b) ?? 99));
  const studied = (roadmap?.nodes ?? []).some((n) => DONE.has(n.status ?? "") || n.status === "in_progress");
  const windows = Array.isArray(avail.data) ? avail.data.length : 0;
  const guideDone = [Boolean(app.courses?.length), Boolean(roadmap), windows > 0, studied];
  const guideCount = guideDone.filter(Boolean).length;
  const guideLinks = [href("upload"), href("roadmap"), href("schedule"), href("roadmap")];

  const setGuide = (v: boolean) => {
    setGuideHidden(v);
    writeJSON(GUIDE_KEY, v);
  };
  const setHiddenList = (list: string[]) => {
    setHidden(list);
    writeJSON(HIDDEN_KEY, list);
  };

  const list = app.courses ?? null;
  const visible = (list ?? []).filter((c) => !hidden.includes(c.id));
  const hiddenCourses = (list ?? []).filter((c) => hidden.includes(c.id));
  const name = app.user?.name?.trim().split(/\s+/).slice(-1)[0] ?? "";

  return (
    <>
      <div className="head">
        <div>
          <h1>{L.title(vi ? name : (app.user?.name ?? ""))}</h1>
        </div>
        <Button href={href("recap")}>{L.recap}</Button>
      </div>
      {SHOW_GETTING_STARTED_GUIDE && !guideHidden && guideCount < 4 && (
        <div className="card tight guide" aria-label={L.guide}>
          <span className="kicker">
            {L.guide} · {L.of(guideCount, 4)}
          </span>
          <div className="row" style={{ gap: 6, flex: 1 }}>
            {L.steps.map((s, i) => (
              <a key={s} href={guideLinks[i]} className={`chip${guideDone[i] ? " teal" : ""}`} style={{ textDecoration: "none" }}>
                {guideDone[i] ? "✓ " : ""}
                {s}
              </a>
            ))}
          </div>
          <Button variant="ghost" sm onClick={() => setGuide(true)}>
            {L.hide}
          </Button>
        </div>
      )}
      <TodayCard L={L} vi={vi} milestones={milestones} roadmaps={shared} />
      {list === null ? (
        <div className="grid g3" style={{ marginTop: 16 }}>
          <Skeleton height={170} />
          <Skeleton height={170} />
        </div>
      ) : !list.length ? (
        <Empty title={L.empty} action={<Button variant="primary" href={href("start")}>{L.empty}</Button>}>
          {L.emptySub}
        </Empty>
      ) : (
        <div className="grid g3" style={{ marginTop: 16 }} aria-label={L.courses} role="list">
          {visible.map((c) => (
            <div role="listitem" key={c.id} className="en-li">
              <CourseCard
                course={c}
                L={L}
                progress={progress.get(c.id)}
                rm={cardRoadmap(c.id)}
                onHide={() => {
                  setHiddenList([...hidden, c.id]);
                  toast(L.hiddenToast);
                }}
              />
            </div>
          ))}
          <div role="listitem" className="en-li">
            <a className="card new-card" href={href("upload")}>
              <div>
                <span className="plus" aria-hidden="true">
                  +
                </span>
                {vi ? "Thêm môn học" : "Add a course"}
                <p className="faint" style={{ fontSize: 12.5, margin: "4px 0 0" }}>
                  {L.newSub}
                </p>
              </div>
            </a>
          </div>
        </div>
      )}
      {hiddenCourses.length > 0 && (
        <div className="en-hidden">
          <Button variant="ghost" sm aria-expanded={showHidden} onClick={() => setShowHidden(!showHidden)}>
            {L.hidden(hiddenCourses.length)}
          </Button>
          {showHidden && (
            <div className="stack" style={{ gap: 6, marginTop: 8 }}>
              {hiddenCourses.map((c) => (
                <div key={c.id} className="row between card tight">
                  <span>{c.title}</span>
                  <Button sm onClick={() => setHiddenList(hidden.filter((x) => x !== c.id))}>
                    {L.unhide}
                  </Button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </>
  );
}
