/**
 * Insights. `#insights`: verified progress, this week's numbers and charts comparing courses,
 * then a course bar. `#insights/<courseId>`: one course only: mastery, stage checks, an estimated
 * grade per assessment (grades.ts: an estimate from the learner's own evidence, never a grade),
 * what to work on next and mastery by week.
 */
// Preview data for the endpoints read here (course insights, weekly report, course workspace).
import { courseTitle } from "../../data/courseTitle";
import "../plan/preview";
import "../roadmap/preview";
import "./insights.css";
import { BackendError, call, errorMessage } from "../../../api/backend";
import { fetchCourseWorkspace } from "../../../api/courseWorkspace";
import { fetchRoadmapGraph } from "../../../api/graph";
import type { Roadmap } from "../../../api/types";
import { latestRoadmap, useApp, type Course } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Bar, Button, Empty, Head, Skeleton } from "../../ui/kit";
import { loadProgress, loadWeekly } from "../plan/api";
import { useL } from "../plan/common";
import type { Workspace } from "../roadmap/model";
import { workspaceOfRoadmap } from "../roadmap/Roadmap";
import { MasteryGradeChart, StatusMixChart, WeekMasteryChart } from "./Charts";
import { estimateCourse, masteryByWeek, statusMix, type CourseEstimate } from "./grades";
import { ProgressCard, WeeklyCard } from "./ProgressCards";

/**
 * The course's latest roadmap as a workspace: one GET /workspace, or, on servers without it
 * (404), built from the latest roadmap and its graph. null without a roadmap.
 */
async function courseWorkspace(course: Course): Promise<Workspace | null> {
  try {
    return (await fetchCourseWorkspace(course.id)) as Workspace;
  } catch (e) {
    if (!(e instanceof BackendError && e.status === 404)) throw e;
  }
  const latest = latestRoadmap(await call<Roadmap[]>(`/courses/${encodeURIComponent(course.id)}/roadmaps`));
  if (!latest) return null;
  const graph = await fetchRoadmapGraph(latest.id).catch(() => null);
  return workspaceOfRoadmap(course.id, course.title, latest, graph);
}

const pct = (x: number) => `${Math.round(x * 100)}%`;
/** HCMUS-style 10-point scale, one decimal. */
const ten = (x: number) => (Math.round(x * 100) / 10).toFixed(1);

type Perf = {
  course: Course;
  name: string;
  /** null: the course has no roadmap yet. */
  data: { est: CourseEstimate; mix: ReturnType<typeof statusMix>; weeks: ReturnType<typeof masteryByWeek> } | null;
  error?: string;
};

const courseName = (c: Course) => (c.code ? `${c.code} · ${courseTitle(c)}` : c.title);

/** Every course's workspace once: the charts compare courses, the browser shows one at a time. */
async function loadPerformance(courses: Course[]): Promise<Perf[]> {
  return Promise.all(
    courses.map(async (course): Promise<Perf> => {
      const name = courseName(course);
      try {
        const ws = await courseWorkspace(course);
        const hasTopics = Boolean(ws && ws.stages.some((s) => !s.hidden && s.type !== "milestone"));
        return { course, name, data: hasTopics && ws ? { est: estimateCourse(ws), mix: statusMix(ws), weeks: masteryByWeek(ws) } : null };
      } catch (e) {
        return { course, name, data: null, error: errorMessage(e) };
      }
    }),
  );
}

export default function Insights({ arg }: { arg?: string }) {
  return arg ? <CourseInsights id={arg} /> : <Overview />;
}

/** `#insights`: the picture across courses. Per-course analytics live on their own page. */
function Overview() {
  const { courses, course } = useApp();
  const L = useL();
  useCrumb([L("Insights", "Phân tích")]);
  const progress = useAsync(courses ? () => loadProgress(courses) : null, [courses]);
  const weekly = useAsync(() => loadWeekly(), []);
  const perf = useAsync(courses ? () => loadPerformance(courses) : null, [courses]);
  const mapped = (perf.data ?? []).filter((p): p is Perf & { data: NonNullable<Perf["data"]> } => Boolean(p.data));
  const failed = (perf.data ?? []).filter((p): p is Perf & { error: string } => Boolean(p.error));

  return (
    <div className="in-screen">
      <Head title={L("Insights", "Phân tích")} sub={<span className="serif">{L("Your progress, performance and estimated grades.", "Tiến độ, kết quả học tập và điểm dự kiến của bạn.")}</span>} />
      <div className="grid g2 in-top">
        <ProgressCard rows={progress} focus={course?.id} />
        <WeeklyCard weekly={weekly} />
      </div>

      {perf.loading || (courses && !perf.data && !perf.error) ? (
        <div className="grid g2 in-charts">
          <Skeleton height={180} />
          <Skeleton height={180} />
        </div>
      ) : perf.error ? (
        <Alert tone="red" action={<Button sm onClick={perf.reload}>{L("Retry", "Thử lại")}</Button>}>
          {perf.error}
        </Alert>
      ) : (
        <>
          {failed.length > 0 && (
            <Alert tone="red" action={<Button sm onClick={perf.reload}>{L("Retry", "Thử lại")}</Button>}>
              {failed.length === 1
                ? `${failed[0].name}: ${failed[0].error}`
                : `${L("Could not load analytics for", "Không tải được phân tích cho")}: ${failed.map((f) => `${f.name} (${f.error})`).join(" · ")}`}
            </Alert>
          )}
          {mapped.length > 0 && (
            <div className="grid g2 in-charts">
              <StatusMixChart rows={mapped.map((p) => ({ id: p.course.id, name: p.course.code || p.name, mix: p.data.mix }))} />
              <MasteryGradeChart rows={mapped.map((p) => ({ id: p.course.id, name: p.course.code || p.name, mastery: p.data.est.mastery ?? 0, grade: p.data.est.grade }))} />
            </div>
          )}
        </>
      )}

      <h2 className="in-h">{L("Course analytics", "Phân tích từng môn")}</h2>
      {courses === null ? (
        <Skeleton height={56} />
      ) : !courses.length ? (
        <Empty title={L("No courses yet", "Chưa có môn học")} action={<Button variant="primary" href={href("upload")}>{L("Add a course", "Thêm môn học")}</Button>} />
      ) : (
        <>
          <p className="faint in-pick-hint">{L("Choose a course to see its performance and estimated grade.", "Chọn một môn để xem kết quả và điểm dự kiến.")}</p>
          <CoursePicker courses={courses} />
        </>
      )}
    </div>
  );
}

/** The course bar: one link per course to its own analytics page. */
function CoursePicker({ courses, current }: { courses: Course[]; current?: string }) {
  const L = useL();
  return (
    <nav className="in-picker" aria-label={L("Choose a course", "Chọn môn học")}>
      {courses.map((c, i) => (
        <a key={c.id} href={href("insights", c.id)} aria-current={c.id === current ? "page" : undefined} style={{ ["--i" as string]: i }}>
          {c.code && <span className="mono in-pick-code">{c.code}</span>}
          <span className="in-pick-title">{courseTitle(c)}</span>
          <span className="in-pick-go" aria-hidden="true">
            →
          </span>
        </a>
      ))}
    </nav>
  );
}

/** `#insights/<courseId>`: analytics for one course only. */
function CourseInsights({ id }: { id: string }) {
  const { courses } = useApp();
  const L = useL();
  const course = courses?.find((c) => c.id === id) ?? null;
  const name = course ? courseName(course) : "";
  useCrumb([{ label: L("Insights", "Phân tích"), href: href("insights") }, course ? course.code || course.title : "…"]);
  const perf = useAsync(course ? () => loadPerformance([course]) : null, [course?.id]);
  const p = perf.data?.[0];

  if (courses && !course)
    return <Empty title={L("Course not found", "Không tìm thấy môn học")} action={<Button href={href("insights")}>{L("Back to Insights", "Về trang Phân tích")}</Button>} />;
  return (
    <div className="in-screen">
      <Head
        title={name || L("Course analytics", "Phân tích môn học")}
        sub={<span className="serif">{L("Performance, estimated grade and progress for this course.", "Kết quả, điểm dự kiến và tiến độ của môn này.")}</span>}
        actions={
          <>
            <Button href={href("insights")}>{L("All courses", "Tất cả môn")}</Button>
            <Button variant="primary" href={href("roadmap", id)}>
              {L("Open roadmap", "Mở lộ trình")}
            </Button>
          </>
        }
      />
      {courses && courses.length > 1 && <CoursePicker courses={courses} current={id} />}
      {!course || perf.loading || (!perf.data && !perf.error) ? (
        <Skeleton height={320} />
      ) : perf.error || p?.error ? (
        <Alert tone="red" action={<Button sm onClick={perf.reload}>{L("Retry", "Thử lại")}</Button>}>
          {perf.error ?? p?.error}
        </Alert>
      ) : !p?.data ? (
        <Empty title={L("No roadmap yet", "Chưa có lộ trình")} action={<Button variant="primary" href={href("syllabus", id)}>{L("Review syllabus", "Xem đề cương")}</Button>}>
          {L("Build a roadmap from the syllabus to see your performance here.", "Hãy dựng lộ trình từ đề cương để xem kết quả ở đây.")}
        </Empty>
      ) : (
        <div className="stack in-detail">
          <section className="card in-course" aria-label={L("Performance", "Kết quả")}>
            <Performance e={p.data.est} />
          </section>
          <div className="grid g2 in-charts">
            <WeekMasteryChart weeks={p.data.weeks} exams={p.data.est.assessments} />
            <StatusMixChart title={L("Stages by status", "Chặng theo trạng thái")} rows={[{ id: p.course.id, name: p.course.code || p.name, mix: p.data.mix }]} />
          </div>
        </div>
      )}
    </div>
  );
}

function Performance({ e }: { e: CourseEstimate }) {
  const L = useL();
  return (
    <>
      <div className="grid in-stats">
        <div className="stat">
          <span className="kicker">{L("Mastery", "Mức thành thạo")}</span>
          <b>{e.mastery != null ? pct(e.mastery) : "—"}</b>
          <Bar value={e.mastery ?? 0} />
        </div>
        <div className="stat">
          <span className="kicker">{L("Stage checks", "Bài kiểm tra chặng")}</span>
          <b>{e.avgCheck != null ? pct(e.avgCheck) : "—"}</b>
          <span className="muted">{e.checks ? L(`average of ${e.checks} taken`, `trung bình ${e.checks} bài đã làm`) : L("none taken yet", "chưa làm bài nào")}</span>
        </div>
        <div className="stat">
          <span className="kicker">{L("Verified", "Đã xác thực")}</span>
          <b>
            {e.verified}/{e.total}
          </b>
          <span className="muted">{L("stages passed", "chặng đã qua")}</span>
        </div>
        <div className="stat in-grade">
          <span className="kicker">{L("Estimated grade", "Điểm dự kiến")}</span>
          <b>{e.grade != null ? `${ten(e.grade)}/10` : "—"}</b>
          <span className="muted">
            {e.grade != null
              ? L(`${pct(e.grade)} · based on ${pct(e.basis)} of the grade weight`, `${pct(e.grade)} · dựa trên ${pct(e.basis)} trọng số điểm`)
              : L("not enough evidence yet", "chưa đủ dữ liệu")}
          </span>
        </div>
      </div>

      {e.assessments.length > 0 && (
        <div className="in-block">
          <div className="kicker">{L("By assessment", "Theo bài đánh giá")}</div>
          {e.assessments.map((a, i) => (
            <div className="in-row" key={a.id} style={{ ["--i" as string]: i }}>
              <span className="in-row-title">{a.title}</span>
              <span className="faint mono in-row-meta">
                {a.week != null ? L(`W${a.week}`, `T${a.week}`) : L("all weeks", "cả khoá")}
                {a.weight ? ` · ${a.weight}%` : ""}
              </span>
              {a.estimate != null ? (
                <>
                  <Bar value={a.estimate} />
                  <span className="mono in-row-val">{pct(a.estimate)}</span>
                </>
              ) : (
                <span className="faint in-row-none">{L("no scores yet for the weeks it covers", "chưa có điểm cho các tuần này")}</span>
              )}
            </div>
          ))}
        </div>
      )}

      {e.weakest.length > 0 && (
        <div className="in-block">
          <div className="kicker">{L("Work on next", "Nên ôn tiếp")}</div>
          <div className="row in-weak">
            {e.weakest.map((w) => (
              <a key={w.id} className="chip amber" href={href("stage", w.id)}>
                {w.title} · {pct(w.score)}
              </a>
            ))}
          </div>
        </div>
      )}

      <p className="faint in-note">
        {L(
          "Estimated from your stage-check scores (or mastery) on the weeks each assessment covers, weighted like your syllabus. A guide, not your official grade.",
          "Ước tính từ điểm kiểm tra chặng (hoặc mức thành thạo) của các tuần mà mỗi bài đánh giá bao phủ, theo trọng số trong đề cương. Chỉ để tham khảo, không phải điểm chính thức.",
        )}
      </p>
    </>
  );
}
