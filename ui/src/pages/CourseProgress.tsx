import { useEffect, useState } from "react";
import { call, errorMessage } from "../api/backend";
import fixture from "../demo-data/pathly-v1-mock.json";
import "./study-tabs.css";

type Insight = {
  course_id: string;
  total_stages: number;
  verified_passed_count: number;
  self_marked_count: number;
  last_test_score_pct: number | null;
  message_vi: string;
  tone: string;
};
type Row = { id: string; title: string; insight?: Insight };

async function loadProgress(preview: boolean): Promise<Row[]> {
  if (preview)
    return Object.values(fixture.insights).map((insight) => ({
      id: insight.course_id,
      insight,
      title:
        Object.values(fixture.course_workspaces).find(
          (w) => w.course_info.id === insight.course_id,
        )?.course_info.title ?? insight.course_id,
    }));
  const courses = await call<{ id: string; title: string }[]>("/courses");
  return Promise.all(
    courses.map(async (course) => {
      try {
        const insight = await call<Insight>(
          `/courses/${encodeURIComponent(course.id)}/insights`,
        );
        if (insight.course_id !== course.id) return course;
        return { ...course, insight };
      } catch {
        return course;
      }
    }),
  );
}

function VerifiedProgress({
  label,
  passed,
  total,
  k12 = false,
}: {
  label: string;
  passed: number;
  total: number;
  k12?: boolean;
}) {
  if (!total) return <p>{k12 ? "Chưa có bước học nào." : "No stages yet."}</p>;
  const safePassed = Math.max(0, Math.min(passed, total));
  return (
    <div className="study-progress">
      <progress aria-label={label} value={safePassed} max={total} />
      <span>
        {Math.round((100 * safePassed) / total)}%{" "}
        {k12 ? "đã xác thực" : "verified"} · {safePassed}/{total}{" "}
        {k12 ? "bước học" : "stages"}
      </span>
    </div>
  );
}

export function CourseProgress({
  preview = false,
  revision = 0,
  k12 = false,
}: {
  preview?: boolean;
  revision?: number;
  k12?: boolean;
}) {
  const [rows, setRows] = useState<Row[]>();
  const [error, setError] = useState("");
  const [retry, reload] = useState(0);
  useEffect(() => {
    let active = true;
    setRows(undefined);
    setError("");
    loadProgress(preview)
      .then((result) => {
        if (active) setRows(result);
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [preview, revision, retry]);

  const missing = rows?.some((row) => !row.insight);
  const total =
    rows?.reduce((sum, row) => sum + (row.insight?.total_stages ?? 0), 0) ?? 0;
  const passed =
    rows?.reduce(
      (sum, row) =>
        sum +
        Math.max(
          0,
          Math.min(
            row.insight?.verified_passed_count ?? 0,
            row.insight?.total_stages ?? 0,
          ),
        ),
      0,
    ) ?? 0;
  return (
    <section
      className="card study-progress-panel"
      aria-label={k12 ? "Tiến độ học tập" : "Course progress"}
    >
      <h2>{k12 ? "Tiến độ học tập" : "Course progress"}</h2>
      {preview && <small>Sample progress</small>}
      {error || missing ? (
        <p role="status">
          {error ||
            "Some course insights are unavailable. Overall progress will appear when all courses load."}{" "}
          <button type="button" onClick={() => reload((n) => n + 1)}>
            {k12 ? "Thử lại tiến độ" : "Retry progress"}
          </button>
        </p>
      ) : !rows ? (
        <p role="status">Loading progress…</p>
      ) : !rows.length ? (
        <p>{k12 ? "Chưa có môn học nào." : "No courses yet."}</p>
      ) : (
        <VerifiedProgress
          label={k12 ? "Tiến độ tổng" : "Overall progress"}
          passed={passed}
          total={total}
          k12={k12}
        />
      )}
      {rows?.length ? (
        <div className="study-progress-courses">
          {rows.map(({ id, title, insight }) => (
            <article key={id}>
              <h3>{title}</h3>
              {insight ? (
                <>
                  <VerifiedProgress
                    label={title}
                    passed={insight.verified_passed_count}
                    total={insight.total_stages}
                    k12={k12}
                  />
                  <p>
                    {insight.self_marked_count}{" "}
                    {k12 ? "tự đánh dấu" : "self-marked"}
                    {insight.last_test_score_pct != null &&
                      ` · ${k12 ? "Bài kiểm tra gần nhất" : "Last test"} ${insight.last_test_score_pct}%`}
                  </p>
                  {insight.message_vi && (
                    <p
                      lang="vi"
                      className="course-insight"
                      data-tone={insight.tone}
                    >
                      {insight.message_vi}
                    </p>
                  )}
                </>
              ) : (
                <p>{k12 ? "Chưa tải được nhận xét" : "Insight unavailable"}</p>
              )}
            </article>
          ))}
        </div>
      ) : null}
    </section>
  );
}
