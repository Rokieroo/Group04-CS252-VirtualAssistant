/** Progress cards shown on Insights: verified progress per course (with Mina's note) and this week's numbers. */
import "../plan/plan.css";
import { Alert, Bar, Button, Chip, Skeleton } from "../../ui/kit";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { loadProgress, loadWeekly, overall } from "../plan/api";
import { useL } from "../plan/common";

export function ProgressCard({ rows, focus }: { rows: ReturnType<typeof useAsync<Awaited<ReturnType<typeof loadProgress>>>>; focus?: string }) {
  const L = useL();
  const { vi } = useApp();
  if (rows.error)
    return (
      <div className="card">
        <Alert tone="red" action={<Button sm onClick={rows.reload}>{L("Retry progress", "Thử lại tiến độ")}</Button>}>
          {rows.error}
        </Alert>
      </div>
    );
  if (!rows.data) return <Skeleton height={200} />;
  const all = overall(rows.data);
  const insight = (rows.data.find((r) => r.id === focus && r.insight) ?? rows.data.find((r) => r.insight))?.insight;
  const note = insightNote(insight, vi);
  return (
    <section className="card" aria-label={L("Course progress", "Tiến độ học tập")}>
      <div className="row between">
        <h3>{L("Course progress", "Tiến độ học tập")}</h3>
        <span className="faint mono" style={{ fontSize: 11 }}>
          {L("verified", "đã xác thực")} · {all.passed}/{all.total} {L("stages", "bước học")}
        </span>
      </div>
      {!rows.data.length ? (
        <p className="muted">{L("No courses yet.", "Chưa có môn học nào.")}</p>
      ) : (
        <>
          <div className="pl-progress" aria-label={L("Overall progress", "Tiến độ tổng")}>
            <Bar value={all.total ? all.passed / all.total : 0} />
          </div>
          <div className="stack" style={{ gap: 10, marginTop: 12 }}>
            {rows.data.map((r) => {
              const t = r.insight?.total_stages ?? 0;
              const p = Math.max(0, Math.min(r.insight?.verified_passed_count ?? 0, t));
              return (
                <div key={r.id}>
                  <div className="row between" style={{ fontSize: 13 }}>
                    <span>{r.title}</span>
                    <span className="faint mono" style={{ fontSize: 11 }}>
                      {r.insight ? `${p}/${t}` : L("Insight unavailable", "Chưa tải được nhận xét")}
                    </span>
                  </div>
                  {r.insight && (
                    <>
                      <Bar value={t ? p / t : 0} />
                      <div className="faint" style={{ fontSize: 12 }}>
                        {r.insight.self_marked_count} {L("self-marked", "tự đánh dấu")}
                        {r.insight.last_test_score_pct != null && ` · ${L("Last test", "Bài kiểm tra gần nhất")} ${r.insight.last_test_score_pct}%`}
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
      {/* Mina's note in the learner's language; the API sends both (#432). */}
      {insight && note.text && (
        <div className="pl-insight" role="note" aria-label={L("Mina's insight", "Nhận xét của Mina")}>
          <div className="row between">
            <span className="kicker">{L("Mina's insight", "Nhận xét của Mina")}</span>
            <Chip tone={insight.tone === "nudge" ? "amber" : insight.tone === "celebrate" ? "teal" : "lav"}>{toneLabel(insight.tone, L)}</Chip>
          </div>
          <p lang={note.lang}>{note.text}</p>
        </div>
      )}
    </section>
  );
}

/** Mina's note in the app's language; an English learner gets the Vietnamese note only from an older server. */
export function insightNote(insight: { message_vi?: string; message_en?: string } | undefined, vi: boolean): { text: string; lang: "vi" | "en" } {
  if (!vi && insight?.message_en) return { text: insight.message_en, lang: "en" };
  return { text: insight?.message_vi ?? "", lang: "vi" };
}

/** CourseInsightsOut.tone is encourage | nudge | celebrate (pathly-v1 §5.5). */
function toneLabel(tone: string, L: (en: string, vi: string) => string) {
  if (tone === "nudge") return L("Nudge", "Nhắc nhẹ");
  if (tone === "celebrate") return L("Celebrate", "Chúc mừng");
  if (tone === "encourage") return L("Encourage", "Động viên");
  return tone;
}

export function WeeklyCard({ weekly }: { weekly: ReturnType<typeof useAsync<Awaited<ReturnType<typeof loadWeekly>>>> }) {
  const L = useL();
  if (weekly.error)
    return (
      <div className="card">
        <Alert tone="red" action={<Button sm onClick={weekly.reload}>{L("Retry weekly summary", "Thử lại tổng kết tuần")}</Button>}>
          {weekly.error}
        </Alert>
      </div>
    );
  if (!weekly.data) return <Skeleton height={200} />;
  const r = weekly.data.report;
  return (
    <section className="card" aria-label={L("This week's progress", "Tiến độ tuần này")}>
      <div className="row between">
        <h3>{L("This week", "Tuần này")}</h3>
        <a href={href("recap")} className="faint pl-recap" style={{ fontSize: 12.5 }}>
          {L("Weekly recap →", "Tổng kết tuần →")}
        </a>
      </div>
      <div className="grid g3 pl-stats">
        <div className="stat">
          <span className="kicker">{L("Tasks", "Nhiệm vụ")}</span>
          <b>
            {r.completed_tasks}/{r.total_tasks}
          </b>
          <span className="muted" style={{ fontSize: 12 }}>{L("due this week, done", "đến hạn tuần này đã xong")}</span>
        </div>
        <div className="stat">
          <span className="kicker">{L("Studied", "Đã học")}</span>
          <b>{r.completed_minutes}m</b>
          <span className="muted" style={{ fontSize: 12 }}>
            {L(`of ${r.planned_minutes} min planned`, `trên ${r.planned_minutes} phút dự kiến`)}
          </span>
        </div>
        <div className="stat">
          <span className="kicker">{L("Missed", "Đã lỡ")}</span>
          <b style={r.missed_sessions ? { color: "var(--amber)" } : undefined}>{r.missed_sessions}</b>
          <span className="muted" style={{ fontSize: 12 }}>{L("sessions", "phiên học")}</span>
        </div>
      </div>
      <Bar value={r.planned_minutes ? r.completed_minutes / r.planned_minutes : 0} />
    </section>
  );
}
