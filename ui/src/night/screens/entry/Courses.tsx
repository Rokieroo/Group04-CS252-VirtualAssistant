import { useState } from "react";
import { call } from "../../../api/backend";
import { fetchDueReviews } from "../../../api/reviews";
import type { Roadmap, RoadmapNode } from "../../../api/types";
import { useApp, type Course } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href, navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Bar, Button, Empty, More, Skeleton, useToast } from "../../ui/kit";
import "./preview";
import "./entry.css";

type Activity = { title: string; minutes: number; reason: string; kind: "review" | "study"; node_id?: string | null };
type Day = { day: string; total_minutes: number; free_minutes: number; items: Activity[]; deferred: Activity[] };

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
const latest = (list: Roadmap[]) => [...list].sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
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
    stagesDue: vi ? "Chặng đến hạn" : "Stages due",
    reviews: vi ? "Thẻ ôn tập" : "Reviews due",
    upcoming: vi ? "Sắp tới" : "Coming up",
    nothingDue: vi ? "Không có chặng nào hôm nay." : "Nothing due today.",
    noReviews: vi ? "Không có thẻ nào." : "No cards due.",
    noMilestones: vi ? "Chưa có mốc nào." : "No milestones yet.",
    cards: (n: number) => (vi ? `${n} thẻ` : `${n} card${n === 1 ? "" : "s"}`),
    week: (n: number) => (vi ? `Tuần ${n}` : `Week ${n}`),
    min: vi ? "phút" : "min",
    guide: vi ? "Bắt đầu" : "Getting started",
    of: (a: number, b: number) => (vi ? `${a} / ${b}` : `${a} of ${b}`),
    steps: vi ? ["Tải đề cương lên", "Xem bản đồ", "Đặt giờ rảnh", "Học một chặng"] : ["Upload a syllabus", "Check the map", "Set free time", "Study a stage"],
    hide: vi ? "Ẩn" : "Hide",
    showGuide: vi ? "Xem lại hướng dẫn" : "Show getting started",
    courses: vi ? "Môn học của bạn" : "Your courses",
    open: vi ? "Mở lộ trình" : "Open roadmap",
    next: vi ? "Tiếp theo" : "Next",
    allDone: vi ? "Đã xong mọi chặng" : "Every stage done",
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

/**
 * The course whose latest roadmap holds `nodeId`. /today lists stages from every course, but the
 * stage page looks the node up in the selected course's roadmap. null when no course has it.
 */
async function stageCourse(nodeId: string, current: { courseId?: string; roadmap?: Roadmap | null }, courses: Course[]): Promise<string | null> {
  if (current.courseId && current.roadmap?.nodes.some((n) => n.id === nodeId)) return current.courseId;
  const others = courses.filter((c) => c.id !== current.courseId);
  const found = await Promise.all(
    others.map((c) =>
      call<Roadmap[]>(`/courses/${encodeURIComponent(c.id)}/roadmaps`)
        .then((list) => (latest(list)?.nodes.some((n) => n.id === nodeId) ? c.id : null))
        .catch(() => null),
    ),
  );
  return found.find(Boolean) ?? null;
}

/** Today card (#336): stages due, review cards due, upcoming milestones. */
export function TodayCard({ L, vi, milestones }: { L: Labels; vi: boolean; milestones: RoadmapNode[] }) {
  const { course, roadmap, courses, setCourseId } = useApp();
  const day = useAsync(() => call<Day>("/today"), []);
  const due = useAsync(() => fetchDueReviews(50), []);
  const stages = day.data ? [...(day.data.items ?? []), ...(day.data.deferred ?? [])].filter((a) => a.kind === "study" && a.node_id).slice(0, 3) : [];
  const reviewMinutes = Math.max(1, Math.round((due.data?.length ?? 0) * 1));
  return (
    <section className="card today" aria-label={L.today}>
      <div>
        <div className="kicker">{L.stagesDue}</div>
        {day.loading ? (
          <Skeleton height={28} />
        ) : day.error ? (
          <Alert tone="red" action={<Button sm onClick={day.reload}>{L.retry}</Button>}>
            {day.error}
          </Alert>
        ) : stages.length ? (
          stages.map((a) => (
            <a
              key={a.node_id!}
              className="today-item"
              href={href("stage", a.node_id!)}
              onClick={(e) => {
                if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                const id = a.node_id!;
                // Select the stage's own course first, or the stage page searches the wrong roadmap.
                void stageCourse(id, { courseId: course?.id, roadmap }, courses ?? []).then((owner) => {
                  if (owner && owner !== course?.id) setCourseId(owner);
                  navigate("stage", id);
                });
              }}
            >
              <i className="dot st-available" style={{ background: "var(--c)" }} aria-hidden="true" />
              <span className="wiki en-ellipsis">{a.title}</span>
              <span className="faint">
                {a.minutes} {L.min}
              </span>
            </a>
          ))
        ) : (
          <div className="today-item faint">{L.nothingDue}</div>
        )}
      </div>
      <div>
        <div className="kicker">{L.reviews}</div>
        {due.loading ? (
          <Skeleton height={28} />
        ) : due.error ? (
          <Alert tone="red" action={<Button sm onClick={due.reload}>{L.retry}</Button>}>
            {due.error}
          </Alert>
        ) : due.data?.length ? (
          <a className="today-item" href={href("review")}>
            <i className="dot" style={{ background: "var(--amber)" }} aria-hidden="true" />
            <span>{L.cards(due.data.length)}</span>
            <span className="faint">
              ~{reviewMinutes} {L.min}
            </span>
          </a>
        ) : (
          <div className="today-item faint">{L.noReviews}</div>
        )}
      </div>
      <div>
        <div className="kicker">{L.upcoming}</div>
        {milestones.length ? (
          milestones.slice(0, 3).map((m) => (
            <div key={m.id} className="today-item">
              <span className="en-ellipsis">{m.title}</span>
              <span className="faint">{m.due_at ? shortDate(m.due_at, vi) : milestoneWeek(m) ? L.week(milestoneWeek(m)!) : ""}</span>
            </div>
          ))
        ) : (
          <div className="today-item faint">{L.noMilestones}</div>
        )}
      </div>
    </section>
  );
}

function CourseCard({ course, L, onHide }: { course: Course; L: Labels; onHide: () => void }) {
  const { setCourseId, k12 } = useApp();
  const rm = useAsync(() => call<Roadmap[]>(`/courses/${encodeURIComponent(course.id)}/roadmaps`).then(latest), [course.id]);
  const topics = rm.data?.nodes.filter((n) => n.type === "topic") ?? [];
  const done = topics.filter((n) => DONE.has(n.status ?? "")).length;
  const pct = topics.length ? Math.round((done / topics.length) * 100) : 0;
  const next = topics.find((n) => !DONE.has(n.status ?? "") && n.status !== "locked");
  const open = () => {
    setCourseId(course.id);
    navigate("roadmap");
  };
  const code = course.code || (course.level === "k12" ? "K-12" : k12 ? "MÔN HỌC" : "COURSE");
  const title = course.code ? course.title.replace(/^.*?·\s*/, "") : course.title;
  return (
    <div className="card hover course-card en-course">
      <div className="row between" style={{ flexWrap: "nowrap" }}>
        <span className="code">{code}</span>
        <More label={`${L.open}: ${course.title}`} items={[{ label: L.open, run: open }, { label: L.hide, run: onHide }]} />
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
          <Bar value={pct / 100} />
          <div className="row between" style={{ fontSize: 13, flexWrap: "nowrap" }}>
            <span className="muted en-ellipsis">{!rm.data ? L.noRoadmap : next ? `${L.next}: ${next.title}` : L.allDone}</span>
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
  const vi = app.k12;
  const L = labels(vi);
  const toast = useToast();
  useCrumb([L.courses]);
  const [guideHidden, setGuideHidden] = useState(() => readJSON(GUIDE_KEY, false));
  const [hidden, setHidden] = useState<string[]>(() => readJSON(HIDDEN_KEY, []));
  const [showHidden, setShowHidden] = useState(false);
  const avail = useAsync(() => call<unknown[]>("/availability").catch(() => [] as unknown[]), []);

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
  const name = app.user?.name?.split(" ").slice(-1)[0] ?? "";

  return (
    <>
      <div className="head">
        <div>
          <h1>{L.title(vi ? name : (app.user?.name ?? ""))}</h1>
        </div>
        <div className="row">
          {guideHidden && guideCount < 4 && (
            <Button variant="ghost" sm onClick={() => setGuide(false)}>
              {L.showGuide}
            </Button>
          )}
          <Button href={href("recap")}>{L.recap}</Button>
        </div>
      </div>
      {!guideHidden && guideCount < 4 && (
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
      <TodayCard L={L} vi={vi} milestones={milestones} />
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
