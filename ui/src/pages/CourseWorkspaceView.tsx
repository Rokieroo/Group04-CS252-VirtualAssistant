import { LibraryLink } from "./LibraryLink";
import { fetchSavedSyllabus } from "../api/syllabus";
import { fetchRoadmapGraph } from "../api/graph";
import { setNodeKnown } from "../api/placement";
import { BackendError, call } from "../api/backend";
import { useEffect, useRef, useState } from "react";
import {
  acceptChanges,
  fetchCourseWorkspace,
  proposeChanges,
  type CourseWorkspace,
  type Proposal,
} from "../api/courseWorkspace";
import fixture from "../demo-data/pathly-v1-mock.json";

export const workspaceSamples = Object.values(fixture.course_workspaces).map(
  (w) => w.course_info,
);
type AcceptRequest = Parameters<typeof acceptChanges>;

type Props = {
  courseId: string;
  preview: boolean;
  k12: boolean;
  /** `notice` carries an unresolved Apply warning into the fallback view. */
  onMissing?: (roadmapId?: string, notice?: string) => void;
  back: () => void;
  library: () => void;
  mina?: (prompt: string, nodeId?: string, topic?: string) => void;
};

export function CourseWorkspaceView(props: Props) {
  return <CourseDetail key={props.courseId} {...props} />;
}

const schoolStatus: Record<string, string> = {
  available: "Có thể học", in_progress: "Đang học", verified_passed: "Đã đạt",
  self_marked: "Đã tự đánh dấu", locked: "Đã khóa", needs_review: "Cần ôn tập",
};

function CourseDetail({ courseId, preview, k12, back, library, mina, onMissing }: Props) {
  const [data, setData] = useState<CourseWorkspace>();
  const [error, setError] = useState("");
  const [version, reload] = useState(0);
  // Stage writes reload the workspace and remount the form. Keep the retry with its course.
  const [pending, setPending] = useState<AcceptRequest>();
  const inFlight = useRef<symbol | null>(null);
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState("");
  function refresh(message: string) {
    inFlight.current = null;
    setApplying(false);
    setPending(undefined);
    setApplyError("");
    setNotice(message);
    reload(v => v + 1);
  }
  async function submitApply(request: AcceptRequest) {
    if (inFlight.current) return;
    const owner = Symbol();
    inFlight.current = owner;
    setApplying(true);
    setApplyError("");
    try {
      await acceptChanges(...request);
      if (inFlight.current !== owner) return;
      refresh(k12 ? "Đã áp dụng các thay đổi đã chọn." : "Selected changes applied.");
    } catch (e) {
      if (inFlight.current !== owner) return;
      if (!(e instanceof BackendError) || !e.status || e.status >= 500 || e.status === 408) {
        setPending(request);
      } else if (e.status === 404 || e.status === 409) {
        refresh(e.status === 404
          ? (k12 ? "Đề xuất không còn khả dụng. Kiểm tra lộ trình trước khi yêu cầu lại." : "Proposal unavailable or expired. Check the roadmap before requesting new suggestions.")
          : (k12 ? "Đề xuất đã thay đổi. Hãy kiểm tra lộ trình đã lưu." : "Proposal conflict. Check the saved roadmap before requesting new suggestions."));
      } else {
        setApplyError(k12 ? "Không thể áp dụng thay đổi. Hãy kiểm tra lộ trình." : e.message);
      }
    } finally {
      if (inFlight.current === owner) {
        inFlight.current = null;
        setApplying(false);
      }
    }
  }

  const [marking, setMarking] = useState(false);
  const [stageError, setStageError] = useState("");
  // Outlives the reload that unmounts the proposal form, so the receipt stays visible.
  const [notice, setNotice] = useState("");
  const missing = useRef(onMissing);
  missing.current = onMissing;
  const shown = useRef(notice);
  shown.current = notice;
  const labels = fixture.label_maps[k12 ? "k12" : "university"];
  useEffect(() => {
    let active = true;
    setError("");
    setData(undefined);
    // A learner who opted in sees the flags again after a write, not the opt-in button.
    setPlacement((p) => (p === "loaded" ? "loading" : "idle"));
    const load = async () => {
      const workspace = preview
        ? Object.values(fixture.course_workspaces).find(
            (w) => w.course_info.id === courseId,
          )
        : await fetchCourseWorkspace(courseId);
      if (!workspace) throw new Error("Course workspace unavailable.");
      if (!active) return;
      setData(workspace);
    };
    void load().catch(async (e) => {
      if (!active) return;
      if (e instanceof BackendError && e.status === 404 && missing.current) {
        try {
          // A roadmap id from the URL counts only if it is one of this course's roadmaps.
          const hinted = new URLSearchParams(location.search).get("kg_roadmap");
          const roadmaps = await call<{ id: string }[]>(`/courses/${encodeURIComponent(courseId)}/roadmaps`);
          const saved = roadmaps.find((r) => r.id === hinted)?.id ?? roadmaps[0]?.id;
          if (active) missing.current?.(saved, shown.current || undefined);
        } catch (fallbackError) {
          if (active) setError(k12 ? "Không tải được lộ trình đã lưu." : fallbackError instanceof Error ? fallbackError.message : "Could not load saved roadmaps.");
        }
      } else setError(k12 ? "Không tải được môn học." : e.message);
    });
    return () => {
      active = false;
    };
  }, [courseId, preview, version, k12]);
  // Current workspaces include known (including explicit null). On older servers,
  // only build the full graph if the learner requests placement controls.
  const [placement, setPlacement] = useState<"idle" | "loading" | "error" | "loaded">("idle");
  const missingPlacement = !preview && data?.roadmap_id && data.stages.some(
    stage => !stage.hidden && stage.origin === "syllabus" && stage.known === undefined,
  );
  useEffect(() => {
    if (placement !== "loading" || !data) return;
    if (!missingPlacement || !data.roadmap_id) {
      setPlacement("idle");
      return;
    }
    let active = true;
    void fetchRoadmapGraph(data.roadmap_id).then(graph => {
      if (!active) return;
      const flags = new Map(graph.nodes.map(node => [node.id, node.known]));
      setData({ ...data, stages: data.stages.map(stage => stage.known === undefined
        ? { ...stage, known: flags.get(stage.node_id) } : stage) });
      setPlacement("loaded");
    }).catch(() => { if (active) setPlacement("error"); });
    return () => { active = false; };
  }, [placement, data, missingPlacement]);
  // Older responses omit resolved_week. An explicit null means unscheduled.
  const stages = data?.stages.filter((s) => !s.hidden).map((stage) => ({
    ...stage,
    week: stage.resolved_week === undefined ? stage.week : stage.resolved_week,
  })) ?? [];
  const weeks = [
    ...stages.map((s) => s.week),
    ...(data?.assessments.map((a) => a.resolved_week) ?? []),
  ];
  const numbered = Array.from(
    { length: Math.max(0, ...weeks.map((w) => w ?? 0)) },
    (_, i) => i + 1,
  );
  const groups: (number | null)[] = weeks.includes(null)
    ? [...numbered, null]
    : numbered;
  return (
    <section className="card core-panel course-workspace" aria-label={k12 ? "Chi tiết môn học" : "Course workspace"}>
      <button onClick={back}>{k12 ? "Quay lại tổng quan lộ trình" : "Back to roadmap overview"}</button>
      {notice && <p role="status">{notice}</p>}
      {error ? (
        <div role="alert">
          {error} <button onClick={() => reload((v) => v + 1)}>{k12 ? "Thử lại" : "Retry"}</button>
        </div>
      ) : !data ? (
        <p role="status">{k12 ? "Đang tải môn học…" : "Loading course…"}</p>
      ) : (
        <>
          <h2>{data.course_info.title}</h2>
          {preview && <small>{k12 ? "Bản xem trước môn học" : "Recorded course preview"}</small>}
          <details open>
            <summary>{labels.course_info}</summary>
            <p>{[data.course_info.code, data.course_info.description].filter(Boolean).join(" · ")}</p>
            {(data.course_info.term_start || data.course_info.term_end) && (
              <p>{[data.course_info.term_start, data.course_info.term_end].filter(Boolean).join(" – ")}</p>
            )}
          </details>
          <details>
            <summary>{labels.outcomes}</summary>
            {data.outcomes.length ? (
              data.outcomes.map((o) => (
                <p key={o.code}>
                  {o.code} · {o.text}
                </p>
              ))
            ) : (
              <p>{k12 ? "Chưa có mục tiêu bài học." : "No outcomes supplied."}</p>
            )}
          </details>
          {stageError && <p role="alert">{stageError}</p>}
          <details open>
            <summary>{labels.content}</summary>
            {missingPlacement && placement !== "loaded" && (
              <button type="button" disabled={placement === "loading"} onClick={() => setPlacement("loading")}>
                {placement === "error" ? (k12 ? "Thử lại" : "Retry loading known topics")
                  : (k12 ? "Quản lý chủ đề đã biết" : "Manage known topics")}
              </button>
            )}
            {!groups.length && <p>{k12 ? "Chưa có bài học theo lịch." : "No stages scheduled."}</p>}
            {groups.map((w) => (
              <details className="workspace-week" key={w ?? "undated"}>
                <summary>
                  {w === null ? (k12 ? "Chưa xếp lịch" : "Unscheduled") : (k12 ? "Tuần " : "Week ") + w}
                </summary>
                {stages
                  .filter((s) => s.week === w)
                  .map((s) => (
                    <p key={s.node_id}>
                      {s.title} ·{" "}
                      {s.origin === "user_custom" ? (k12 ? "Tự thêm" : "Added by you") : (k12 ? "Syllabus gốc" : "Original syllabus")}{" "}
                      · {(k12 && schoolStatus[s.status]) || s.status.replaceAll("_", " ")}
                      {s.gate_locked && s.status !== "locked" && (k12 ? " · Đã khóa" : " · Locked")}
                      {s.mastery != null && (
                        <span> · {k12 ? "Mức độ nắm vững" : "Mastery"} {Math.round(s.mastery * 100)}%</span>
                      )}
                      {s.best_test_score != null && (
                        <span> · {k12 ? "Điểm cao nhất" : "Best score"} {s.best_test_score}%</span>
                      )}
                      {mina && !s.gate_locked && (
                        <button type="button" onClick={() => mina(
                          k12 ? "Giúp mình ôn " + s.title + " trong môn " + data.course_info.title + "."
                            : "Help me review " + s.title + " in " + data.course_info.title + ".",
                          s.node_id, s.title,
                        )}>{k12 ? "Hỏi Mina" : "Ask Mina"}</button>
                      )}
                      {!preview && s.origin === "syllabus" && s.known !== undefined && (
                        <button
                          disabled={marking}
                          onClick={async () => {
                            setMarking(true);
                            setStageError("");
                            try {
                              await setNodeKnown(s.node_id, !s.known);
                              reload((v) => v + 1);
                            } catch (e) {
                              setStageError(
                                k12 ? "Không cập nhật được chặng." : e instanceof Error
                                  ? e.message
                                  : "Could not update stage.",
                              );
                            } finally {
                              setMarking(false);
                            }
                          }}
                        >
                          {s.known ? (k12 ? "Bỏ đánh dấu" : "Unmark known") : (k12 ? "Đánh dấu đã biết" : "Mark as known")}
                        </button>
                      )}
                    </p>
                  ))}
                {data.assessments
                  .filter((a) => a.resolved_week === w)
                  .map((a) => (
                    <p key={a.id}>{a.title}</p>
                  ))}
              </details>
            ))}
          </details>
          <details>
            <summary>{labels.assessment}</summary>
            {data.assessments.length ? (
              data.assessments.map((a) => (
                <p key={a.id}>
                  {a.title} ·{" "}
                  {a.resolved_week == null
                    ? (k12 ? "Chưa xếp lịch" : "Unscheduled")
                    : "W" + a.resolved_week}{" "}
                  · {a.weight}%
                </p>
              ))
            ) : (
              <p>{k12 ? "Chưa có bài kiểm tra." : "No assessments supplied."}</p>
            )}
          </details>
          <details>
            <summary>{labels.textbook}</summary>
            {data.textbooks.length ? (
              data.textbooks.map((b) => (
                <p key={b.id}>
                  {b.title} · {b.authors}{" "}
                  <button onClick={library}>{k12 ? "Mở thư viện môn học" : "Open course Library"}</button>
                </p>
              ))
            ) : (
              <p>{k12 ? "Chưa có sách giáo khoa." : "No textbooks supplied."}</p>
            )}
          </details>
          {data.roadmap_id ? <ProposalReview
            k12={k12}
            id={courseId}
            course={data}
            preview={preview}
            pending={pending}
            applying={applying}
            applyError={applyError}
            submitApply={submitApply}
            refresh={refresh}
            mina={mina}
          /> : <p>{k12 ? "Cần có lộ trình để cá nhân hóa." : "Personalization is available once a roadmap exists."}</p>}
        </>
      )}
    </section>
  );
}

function describeChange(change: Proposal["changes"][number], k12: boolean) {
  const value = change.to_value;
  const fields = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const minutes = k12 ? "phút" : "min";
  switch (change.action) {
    case "adjust_minutes":
      return (k12 ? "Thời lượng mới" : "New study time") + " · " + value + " " + minutes;
    case "skip_known":
      return k12 ? "Bỏ qua nội dung đã biết" : "Skip this familiar topic";
    case "add_foundation":
      return [k12 ? "Bổ sung kiến thức nền" : "Add foundation lesson", fields.title,
        fields.duration_minutes && fields.duration_minutes + " " + minutes].filter(Boolean).join(" · ");
    case "split_week": {
      const details = [
        fields.part_minutes != null ? `${fields.part_minutes} ${minutes}` : "",
        fields.next_week != null ? `${k12 ? "vào tuần" : "in week"} ${fields.next_week}` : "",
      ].filter(Boolean).join(" ");
      return [k12 ? "Chia bài" : "Split lesson", details].filter(Boolean).join(" · ");
    }
    case "reorder_within_week": {
      const raw = fields.position ?? fields.order ?? value;
      const target = typeof raw === "string" || typeof raw === "number" ? String(raw) : "";
      return [k12 ? "Vị trí mới trong tuần" : "New position within week", target].filter(Boolean).join(" · ");
    }
    default:
      return change.action.replaceAll("_", " ");
  }
}

function ProposalReview({
  k12,
  id,
  course,
  preview,
  refresh,
  pending,
  applying,
  applyError,
  submitApply,
  mina,
}: {
  k12: boolean;
  id: string;
  course: CourseWorkspace;
  preview: boolean;
  pending?: AcceptRequest;
  applying: boolean;
  applyError: string;
  submitApply: (request: AcceptRequest) => Promise<void>;
  refresh: (notice: string) => void;
  mina?: Props["mina"];
}) {
  const [goal, setGoal] = useState("");
  const [hours, setHours] = useState(5);
  const [level, setLevel] = useState("basic");
  const [proposal, setProposal] = useState<Proposal>();
  const goalInput = useRef<HTMLInputElement>(null);
  const [skipped, setSkipped] = useState<number[]>([]);
  const [chosen, setChosen] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [original, setOriginal] = useState<{ goal: string; hours: number; level: string }>();
  function beginRevision() {
    if (proposal && !original) setOriginal({ goal, hours, level });
    setError("");
  }
  const locked = busy || applying || Boolean(pending);
  const uncertain = k12 ? "Chưa xác nhận được thay đổi. Hãy thử lại hoặc tải lại môn học để kiểm tra."
    : "Could not confirm whether the changes were saved. Retry or reload the course to check.";
  async function apply() {
    if (busy || preview) return;
    let request = pending;
    if (!request) {
      if (!proposal || !chosen.length) return;
      request = [id, proposal.proposal_id, [...chosen], crypto.getRandomValues(new Uint32Array(4)).join("-")];
    }
    await submitApply(request);
  }

  async function requestSuggestions() {
    setBusy(true);
    setError("");
    try {
      const result = preview ? fixture.roadmap_proposal_sample : await proposeChanges(id, hours, goal, level);
      setOriginal(undefined);
      setSkipped([]);
      setProposal(result);
      setChosen([]);
    } catch (e) {
      setError(k12 ? "Không thể tải đề xuất. Vui lòng thử lại." : e instanceof Error ? e.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <details open={pending ? true : undefined}>
      <summary>{k12 ? "Cá nhân hóa lộ trình" : "Personalize roadmap"}</summary>
      <form
        onChange={beginRevision}
        onSubmit={(e) => {
          e.preventDefault();
          if (!locked && hours > 0 && hours <= 80 && goal.trim()) void requestSuggestions();
        }}
      >
        <label>
          {k12 ? "Số giờ học mỗi tuần" : "Weekly hours"}
          <input
            required
            type="number"
            min="0"
            disabled={locked}
            step="any"
            max="80"
            value={hours}
            onChange={(e) => setHours(Number(e.target.value))}
          />
        </label>
        <label>
          {k12 ? "Mục tiêu học tập" : "Learning goal"}
          <input
            required
            ref={goalInput}
            disabled={locked}
            maxLength={500}
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
          />
        </label>
        <label>
          {k12 ? "Trình độ" : "Level"}
          <select disabled={locked} value={level} onChange={(e) => setLevel(e.target.value)}>
            {["basic", "intermediate", "advanced"].map((l) => (
              <option key={l} value={l}>{k12 ? ({ basic: "Cơ bản", intermediate: "Trung bình", advanced: "Nâng cao" } as Record<string, string>)[l] : l}</option>
            ))}
          </select>
        </label>
        <button disabled={locked || !goal.trim() || hours <= 0 || hours > 80 || (preview && id !== "crs_cs163")}>
          {k12 ? "Nhận đề xuất" : "Request suggestions"}
        </button>
      </form>
      {original && <div>
        <p>{k12 ? "Yêu cầu mới sẽ thay thế đề xuất hiện tại khi thành công." : "New suggestions will replace this proposal only after a successful request."}</p>
        <button type="button" disabled={busy} onClick={() => {
          setGoal(original.goal);
          setHours(original.hours);
          setLevel(original.level);
          setOriginal(undefined);
          setError("");
        }}>{k12 ? "Hủy chỉnh sửa" : "Cancel revision"}</button>
      </div>}
      {proposal && !original && (
        <>
          <p>{proposal.summary}</p>
          {proposal.changes.map((c, i) => (
            <fieldset key={i} disabled={locked}>
              <legend>
                {course.stages.find((s) => s.node_id === c.node_id)?.title ??
                  (k12 ? "Thay đổi " : "Change ") + (i + 1)}
              </legend>
              <p>
                {describeChange(c, k12)}
              </p>
              <p>{c.reason}</p>
              <label>
                <input
                  type="checkbox"
                  checked={chosen.includes(i)}
                  onChange={(e) => {
                    setSkipped(skipped.filter(x => x !== i));
                    setChosen(
                      e.target.checked
                        ? [...chosen, i]
                        : chosen.filter((x) => x !== i),
                    );
                  }}
                />
                {k12 ? "Chấp nhận thay đổi" : "Accept change (leave unchecked to skip)"}
              </label>
              <button type="button" aria-pressed={skipped.includes(i)} onClick={() => {
                setChosen(chosen.filter(x => x !== i));
                setSkipped(skipped.includes(i) ? skipped.filter(x => x !== i) : [...skipped, i]);
              }}>
                {skipped.includes(i) ? (k12 ? "Hoàn tác bỏ qua" : "Undo skip") : (k12 ? "Bỏ qua" : "Skip")}
              </button>
              <button
                type="button"
                onClick={() => {
                  const title = course.stages.find(s => s.node_id === c.node_id)?.title ?? course.course_info.title;
                  beginRevision();
                  setGoal(((k12 ? "Điều chỉnh " : "Revise ") + title + " — " + describeChange(c, k12) + ": ").slice(0, 500));
                  goalInput.current?.focus();
                }}
              >
                {k12 ? "Sửa yêu cầu" : "Edit request"}
              </button>
            </fieldset>
          ))}
          <button
            disabled={preview || locked || !chosen.length}
            onClick={() => void apply()}
          >
            {k12 ? "Áp dụng thay đổi đã chọn" : "Apply selected changes"}
          </button>
          <button disabled={locked} onClick={() => { setProposal(undefined); setChosen([]); }}>{k12 ? "Bỏ qua đề xuất" : "Dismiss suggestions"}</button>
          {preview && <small>{k12 ? "Thay đổi trong bản xem trước không được lưu." : "Preview changes are not saved."}</small>}
        </>
      )}
      {mina && (
        <button
          onClick={() =>
            mina(
              k12 ? `Nhờ Mina sửa lộ trình môn ${course.course_info.title} (${id}). ${goal}`
                : `Help me revise the roadmap for ${course.course_info.title} (${id}). ${goal}`,
            )
          }
        >
          {k12 ? "Nhờ chatbot sửa" : "Ask Mina to revise"}
        </button>
      )}
      {pending && <div role="alert">
        <p>{uncertain}</p>
        <button disabled={busy || applying} onClick={() => void apply()}>{k12 ? "Thử áp dụng lại" : "Retry apply"}</button>
        <button disabled={busy} onClick={() => refresh(k12 ? "Hãy kiểm tra các thay đổi đã lưu." : "Could not confirm whether the changes were saved. Check the reloaded course.")}>
          {k12 ? "Tải lại môn học" : "Reload course"}
        </button>
      </div>}
      {(error || applyError) && <p role="alert">{error || applyError}</p>}
    </details>
  );
}

type BookList = { id: string; title: string; url?: string | null }[];

async function loadCourseBooks(id: string) {
  const course = encodeURIComponent(id);
  try {
    const result = await call<{ items: BookList }>(`/library?course_id=${course}&kind=textbook`);
    return { books: result.items, fromSyllabus: false };
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  // Earlier servers expose the reading list on the workspace or saved syllabus.
  try {
    const workspace = await fetchCourseWorkspace(id);
    return { books: workspace.textbooks, fromSyllabus: true };
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  const syllabus = await fetchSavedSyllabus(id);
  return {
    books: syllabus.textbooks.map((book, index) => ({ id: `${id}-${index}`, title: book.title })),
    fromSyllabus: true,
  };
}

export function WorkspaceBooks({
  id,
  preview,
  back,
}: {
  id: string;
  preview: boolean;
  back: () => void;
}) {
  const [readingList, setReadingList] = useState<{ books: BookList; fromSyllabus: boolean }>();
  const [error, setError] = useState("");
  const [revision, retry] = useState(0);
  useEffect(() => {
    let active = true;
    setError("");
    setReadingList(undefined);
    const request = preview
      ? Promise.resolve({
          books: fixture.library.items.filter(item => item.course_id === id && item.kind === "textbook"),
          fromSyllabus: false,
        })
      : loadCourseBooks(id);
    void request.then(result => {
      if (active) setReadingList(result);
    }).catch((e) => {
      if (active) setError(e instanceof BackendError && e.status === 404
        ? "This server does not offer the course Library yet." : e.message);
    });
    return () => {
      active = false;
    };
  }, [id, preview, revision]);
  return (
    <section className="card core-panel">
      <button onClick={back}>Back to course</button>
      <h2>Course textbooks</h2>
      {error ? (
        <p role="alert">
          {error} <button onClick={() => retry((v) => v + 1)}>Retry</button>
        </p>
      ) : readingList ? (
        <>
          {readingList.fromSyllabus && <p role="status">Showing textbooks from the course syllabus.</p>}
          {readingList.books.length
            ? readingList.books.map(book => <p key={book.id}><LibraryLink item={book} track={!preview && !readingList.fromSyllabus} /></p>)
            : <p>No textbooks listed for this course.</p>}
        </>
      ) : (
        <p role="status">Loading…</p>
      )}
    </section>
  );
}
