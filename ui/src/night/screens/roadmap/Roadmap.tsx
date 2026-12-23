/**
 * Roadmap (#338): the course in focus as weeks + 5 blocks (course info, outcomes, content,
 * assessments, textbooks) from GET /courses/{id}/workspace, with a Weeks ↔ Graph morph,
 * placement test, syllabus update and AI proposals.
 */
import { courseTitle } from "../../data/courseTitle";
import "./preview";
import "./roadmap.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BackendError, call } from "../../../api/backend";
import { fetchCourseWorkspace } from "../../../api/courseWorkspace";
import type { RoadmapGraphResponse } from "../../../api/graph";
import type { Roadmap as RoadmapT, Syllabus } from "../../../api/types";
import { useApp } from "../../data/AppData";
import { aiDraftLabel } from "../../data/courseOrigin";
import { useAsync } from "../../data/useAsync";
import { href, navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Empty, Head, IconButton, More, Skeleton, useToast } from "../../ui/kit";
import { PlacementModal, SyllabusUpdateModal } from "./Dialogs";
import { useLabels } from "./labels";
import { buildModel, overloadedWeeks, short, workspaceFromParts, type Workspace } from "./model";
import { Proposals, type ProposalsHandle } from "./Proposals";
import { RoadmapViews } from "./RoadmapViews";

const enc = encodeURIComponent;
const MAPPED_WINDOW_MS = 15 * 60 * 1000;

/** The workspace, or one built from the saved roadmap/edges/syllabus on servers without it. */
export async function loadWorkspace(
  courseId: string,
  title: string,
  roadmap: RoadmapT | null,
  graph: RoadmapGraphResponse | null,
): Promise<Workspace> {
  try {
    return (await fetchCourseWorkspace(courseId)) as Workspace;
  } catch (e) {
    if (!(e instanceof BackendError && e.status === 404)) throw e;
  }
  return workspaceOfRoadmap(courseId, title, roadmap, graph);
}

/** The workspace built from a roadmap's parts, for servers without GET /workspace. */
export async function workspaceOfRoadmap(
  courseId: string,
  title: string,
  roadmap: RoadmapT | null,
  graph: RoadmapGraphResponse | null,
): Promise<Workspace> {
  const [edges, syllabus] = await Promise.all([
    roadmap ? call<{ parent_id: string; child_id: string; kind: string }[]>(`/roadmaps/${enc(roadmap.id)}/edges`).catch(() => []) : Promise.resolve([]),
    call<Syllabus>(`/courses/${enc(courseId)}/syllabus`).catch(() => null),
  ]);
  return workspaceFromParts({ courseId, title, roadmap, edges, syllabus, graph });
}

/** Flip between each course's roadmap in place (only shown with more than one course). */
function CourseSwitch({ label }: { label: string }) {
  const { course, courses, setCourseId } = useApp();
  if (!course || !courses || courses.length < 2) return null;
  return (
    <select
      className="rm-course"
      aria-label={label}
      value={course.id}
      onChange={(e) => {
        setCourseId(e.target.value);
        // The hash may pin the old course (#roadmap/<id>); replace it so Back is not a course switch.
        navigate("roadmap", e.target.value, true);
      }}
    >
      {courses.map((c) => (
        <option key={c.id} value={c.id}>
          {c.code ? `${c.code} · ${courseTitle(c)}` : c.title}
        </option>
      ))}
    </select>
  );
}

/** Storage can throw (blocked site data, private mode): then nothing was dismissed. */
function wasDismissed(key: string) {
  try {
    return Boolean(key) && sessionStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function markDismissed(key: string) {
  if (!key) return;
  try {
    sessionStorage.setItem(key, "1");
  } catch {
    // Blocked storage: the notice still hides for this visit.
  }
}

export default function Roadmap({ arg }: { arg?: string }) {
  const app = useApp();
  const { course, roadmap, graph, vi, setCourseId, reloadRoadmap } = app;
  const L = useLabels();
  const toast = useToast();
  useCrumb(course ? [course.code || course.title, L.roadmap] : [L.roadmap]);

  useEffect(() => {
    if (arg && arg !== course?.id) setCourseId(arg);
  }, [arg, course?.id, setCourseId]);

  const loaded = useAsync(
    course && roadmap !== undefined
      ? () => loadWorkspace(course.id, course.title, roadmap, graph).then((w) => ({ courseId: course.id, w }))
      : null,
    [course?.id, roadmap?.id, roadmap === undefined],
  );
  // useAsync keeps the last reply while the next one loads. After a course switch that is the
  // previous course's workspace: never show it (or send proposals for it) under the new course.
  const fresh = loaded.data && loaded.data.courseId === course?.id ? loaded.data.w : undefined;
  const ws = { data: fresh, error: loaded.error, reload: loaded.reload };
  const model = useMemo(() => (fresh ? buildModel(fresh, { graph, roadmap }) : null), [fresh, graph, roadmap]);
  const [dialog, setDialog] = useState<"placement" | "update" | null>(null);
  // A dialog opened for one course's roadmap must not stay open on the next course.
  useEffect(() => setDialog(null), [course?.id]);
  const proposals = useRef<ProposalsHandle>(null);
  const dismissKey = roadmap ? `rm.mapped.dismissed.${roadmap.id}` : "";
  const [dismissed, setDismissed] = useState(() => wasDismissed(dismissKey));
  useEffect(() => setDismissed(wasDismissed(dismissKey)), [dismissKey]);

  const reload = loaded.reload;
  // A refresh belongs to the course it was started for: a dialog or proposal that finishes after
  // the learner switched course must not reload (and publish) the old course's roadmap and graph.
  // The screen-local workspace reload also needs the screen to still be mounted.
  const owner = course?.id;
  const activeCourse = useRef<string | undefined | null>(owner);
  activeCourse.current = owner;
  // Unmounted (the learner left Roadmap): a refresh that finishes later belongs to no one.
  useEffect(() => {
    activeCourse.current = owner;
    return () => {
      activeCourse.current = null;
    };
  }, [owner]);
  const reloadAll = useCallback(() => {
    // Shared data still refreshes after the learner left Roadmap: reloadRoadmap is bound to
    // `owner`, and AppData refuses it once another course is selected.
    void reloadRoadmap();
    if (activeCourse.current === owner) reload();
  }, [owner, reloadRoadmap, reload]);
  // Closing a dialog returns focus to the More trigger: the menu item that opened it is hidden.
  const moreRef = useRef<HTMLSpanElement>(null);
  const returnFocus = useRef(false);
  const closeDialog = useCallback(() => {
    returnFocus.current = true;
    setDialog(null);
  }, []);
  useEffect(() => {
    if (dialog || !returnFocus.current) return;
    returnFocus.current = false;
    moreRef.current?.querySelector<HTMLElement>("button")?.focus();
  }, [dialog]);

  if (app.courses && !course)
    return (
      <Empty title={L.noCourse} action={<Button variant="primary" href={href("upload")}>{L.upload}</Button>}>
        {L.noCourseBody}
      </Empty>
    );
  if (ws.error && !ws.data)
    return (
      <div className="stack">
        <Head title={course?.title ?? L.roadmap} />
        <Alert tone="red" action={<Button sm onClick={ws.reload}>{L.retry}</Button>}>
          <b>{L.loadFailed}</b> {ws.error}
        </Alert>
      </div>
    );
  if (!course || !ws.data || !model)
    return (
      <div className="stack" aria-busy="true">
        <Skeleton height={64} />
        <Skeleton height={56} />
        <Skeleton height={56} />
        <Skeleton height={240} />
      </div>
    );

  const data = ws.data;
  const title = data.course_info.title || course.title;
  if (!data.roadmap_id && !model.stages.length)
    return (
      <div className="stack">
        <Head title={title} actions={<CourseSwitch label={L.course} />} />
        <Empty title={L.noRoadmap} action={<Button variant="primary" href={href("syllabus", course.id)}>{L.checkSyllabus}</Button>}>
          {L.noRoadmapBody}
        </Empty>
      </div>
    );

  const roadmapId = data.roadmap_id ?? roadmap?.id ?? null;
  const next = model.next;
  const overload = overloadedWeeks(roadmap);
  const overloadExam = overload.length ? model.exams.find((e) => e.week != null && e.week >= Math.min(...overload)) : undefined;
  const overloadWeeks = overload.map((w) => `${L.week} ${w}`).join(", ");
  const byId = new Map(model.stages.map((s) => [s.id, s.title]));
  const cycleText = model.cycle ? [...model.cycle.map(([a]) => byId.get(a) ?? a), byId.get(model.cycle[0][0]) ?? ""].join(" → ") : "";
  const justMapped = roadmap && !dismissed && Date.now() - Date.parse(roadmap.created_at) < MAPPED_WINDOW_MS;

  const outcomes = (
        <details className="outcomes rm-outcomes">
          <summary className="muted">{L.outcomes(data.outcomes.length)}</summary>
          <div className="card tight">
            {data.outcomes.length ? (
              data.outcomes.map((o, i) => (
                <div className="clo" key={`${o.code}-${i}`}>
                  <span className="mono">{o.code || `CLO ${i + 1}`}</span>
                  <span>{o.text}</span>
                  {o.source_page != null && <span className="chip cite rm-cite">p.{o.source_page}</span>}
                </div>
              ))
            ) : (
              <p className="faint">{L.noOutcomes}</p>
            )}
          </div>
        </details>
  );

  const moreItems = [
    { label: L.placement, run: () => setDialog("placement"), disabled: !roadmapId },
    { label: L.updateSyllabus, run: () => setDialog("update"), disabled: !roadmapId },
    { label: L.checkSyllabus, run: () => navigate("syllabus", course.id) },
  ];

  return (
    <div className="rm-screen">
      <Head
        title={title}
        sub={
          <span className="serif">
            {[L.sub(model.current, model.weekCount, model.lit, model.stages.length), aiDraftLabel(course.origin, vi)].filter(Boolean).join(" · ")}
          </span>
        }
        actions={
          <>
            <CourseSwitch label={L.course} />
            {next ? (
              <Button variant="primary" href={href("stage", next.id)}>
                {L.continue(short(next.title, 48))}
              </Button>
            ) : (
              <Button variant="primary" href={href("review")}>
                {L.allDone}
              </Button>
            )}
            <span ref={moreRef} style={{ display: "contents" }}>
              <More label={L.more} items={moreItems} />
            </span>
          </>
        }
      />

      {justMapped && (
        <div className="overload">
          <Alert
            tone="teal"
            icon="✦"
            action={
              <div className="row">
                <Button sm href={href("syllabus", course.id)}>
                  {L.check}
                </Button>
                <IconButton
                  label={L.dismiss}
                  onClick={() => {
                    markDismissed(dismissKey);
                    setDismissed(true);
                  }}
                >
                  ✕
                </IconButton>
              </div>
            }
          >
            <b>{L.justMapped}</b> {L.justMappedBody}
          </Alert>
        </div>
      )}
      {overload.length > 0 && (
        <div className="overload">
          <Alert
            action={
              <Button sm variant="primary" onClick={() => proposals.current?.open(L.overloadGoal(overloadWeeks, overloadExam?.title ?? L.week))}>
                {L.suggestFix}
              </Button>
            }
          >
            <b>{L.overload(overloadWeeks, overloadExam?.title ?? "—")}</b> {L.overloadBody}
          </Alert>
        </div>
      )}
      {model.cycle && (
        <div className="overload">
          <Alert tone="red" icon="⟲" action={<Button sm href={href("graph")}>{L.fixOnGraph}</Button>}>
            <b>{L.cycle}</b> {cycleText}.
          </Alert>
        </div>
      )}
      {ws.error && (
        <div className="overload">
          <Alert tone="red" action={<Button sm onClick={ws.reload}>{L.retry}</Button>}>
            {ws.error}
          </Alert>
        </div>
      )}

      <div className="grid g3 rm-blocks">
        <details className="card tight rm-block">
          <summary>{L.courseInfo}</summary>
          <dl className="rm-info">
            {data.course_info.code && (
              <>
                <dt className="faint">{L.infoCode}</dt>
                <dd className="mono">{data.course_info.code}</dd>
              </>
            )}
            {data.course_info.credits != null && (
              <>
                <dt className="faint">{L.infoCredits}</dt>
                <dd className="mono">{data.course_info.credits}</dd>
              </>
            )}
            {(data.course_info.term_start || data.course_info.term_end) && (
              <>
                <dt className="faint">{L.infoTerm}</dt>
                <dd className="mono">
                  {data.course_info.term_start ?? "?"} → {data.course_info.term_end ?? "?"}
                </dd>
              </>
            )}
          </dl>
          {data.course_info.description && <p className="muted rm-desc">{data.course_info.description}</p>}
        </details>
        <details className="card tight rm-block">
          <summary>{L.assessments(model.exams.length)}</summary>
          {model.exams.length ? (
            model.exams.map((e) => (
              <div className="row between rm-block-row" key={e.id}>
                <span>{e.title}</span>
                <span className="faint mono">
                  {e.week != null ? `${L.week} ${e.week}` : L.unscheduled}
                  {e.weight ? ` · ${e.weight}%` : ""}
                </span>
              </div>
            ))
          ) : (
            <p className="faint">{L.noAssessments}</p>
          )}
        </details>
        <details className="card tight rm-block">
          <summary>{L.textbooks(data.textbooks.length)}</summary>
          {data.textbooks.length ? (
            <>
              {data.textbooks.map((b) => (
                <div className="rm-block-row" key={b.id}>
                  <div>{b.title}</div>
                  <div className="row faint">
                    {b.authors && <span>{b.authors}</span>}
                    {b.source_page != null && <span className="chip cite">p.{b.source_page}</span>}
                  </div>
                </div>
              ))}
              <a className="btn ghost sm" href={href("library")}>
                {L.openLibrary}
              </a>
            </>
          ) : (
            <p className="faint">{L.noTextbooks}</p>
          )}
        </details>
      </div>

      <Proposals
        key={`proposals:${course.id}`}
        ref={proposals}
        courseId={course.id}
        ws={data}
        L={L}
        vi={vi}
        onRefresh={(msg) => {
          toast(msg);
          reloadAll();
        }}
      />

      {model.stages.length ? <RoadmapViews key={course.id} model={model} L={L} aside={outcomes} /> : <><div className="row rm-bar" style={{ justifyContent: "flex-end" }}>{outcomes}</div><Empty title={L.noStages} /></>}

      {dialog === "placement" && roadmapId && (
        <PlacementModal roadmapId={roadmapId} L={L} onClose={closeDialog} onFinished={reloadAll} />
      )}
      {dialog === "update" && roadmapId && (
        <SyllabusUpdateModal roadmapId={roadmapId} L={L} onClose={closeDialog} onChanged={reloadAll} />
      )}
    </div>
  );
}
