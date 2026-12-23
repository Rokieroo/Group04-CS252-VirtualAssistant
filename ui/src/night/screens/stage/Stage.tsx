import "./preview";
import "./stage.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BackendError, errorMessage } from "../../../api/backend";
import { fetchNodeExercises } from "../../../api/exercises";
import { nodeMaterials } from "../../../api/materials";
import { DEFAULT_PASS_THRESHOLD_PCT, type RoadmapNode } from "../../../api/types";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { checkKey, readUnsaved } from "../../data/unsaved";
import { useLivingGraph } from "../../graph/LivingGraph";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Card, Cite, Empty, Skeleton, Tabs, useToast } from "../../ui/kit";
import { courseOfNode } from "../plan/api";
import { stageTone } from "../roadmap/model";
import { fetchSyllabus, recordOpen, setStageProgress, type AssessmentResult } from "./api";
import { useLabels } from "./labels";
import { MyFiles, countStageFiles } from "./MyFiles";
import { Practice } from "./Practice";
import { previewStatus } from "./preview";
import { SourcePage, type SourceRef } from "./SourcePage";
import { Sources } from "./Sources";
import { useStageSources } from "./useStageSources";

type Tab = "sources" | "practice" | "files";
const STUDIED = new Set(["self_marked", "done"]);

/** Stage page (#stage/<roadmapNodeId>): what to study, practice and your files for one stage. */
export default function Stage({ arg }: { arg?: string }) {
  const L = useLabels();
  const { roadmap, graph, course, courses, mode, reloadRoadmap, roadmapError, coursesError, reloadCourses } = useApp();
  const nodes = useMemo(() => (roadmap?.nodes ?? []).filter((n) => n.type !== "milestone"), [roadmap]);
  const node: RoadmapNode | undefined = useMemo(
    () => (arg ? roadmap?.nodes.find((n) => n.id === arg) : nodes.find((n) => n.status !== "verified_passed" && n.status !== "locked") ?? nodes[0]),
    [arg, roadmap, nodes],
  );
  useCrumb([...(course ? [course.code || course.title] : []), { label: L.roadmap, href: href("roadmap") }, node?.title ?? L.stage]);

  if (arg && !node && coursesError) return <LookupError retry={reloadCourses} />;
  if (roadmap === undefined || (arg && !courses)) return <StageLoading />;
  if (arg && !node) {
    if (roadmapError) return <LookupError retry={reloadRoadmap} />;
    const others = (courses ?? []).filter((c) => c.id !== course?.id).map((c) => c.id);
    if (others.length) return <FindStage key={JSON.stringify([arg, course?.id, others])} id={arg} courseIds={others} />;
    return <MissingStage />;
  }
  if (!roadmap) return <Empty title={L.noRoadmap} action={<Button variant="primary" href={href("roadmap")}>{L.backRoadmap}</Button>} />;
  if (!node) return <MissingStage />;
  return <StageView key={node.id} node={node} all={roadmap.nodes} graph={graph} courseId={course?.id} soft={course?.gating_mode === "soft"} preview={mode === "preview"} reloadRoadmap={reloadRoadmap} />;
}

function StageLoading() {
  return (
    <div className="stack" aria-busy="true">
      <Skeleton height={90} />
      <Skeleton height={320} />
    </div>
  );
}

function MissingStage() {
  const L = useLabels();
  return <Empty title={L.notFoundStage} action={<Button variant="primary" href={href("roadmap")}>{L.backRoadmap}</Button>} />;
}

function LookupError({ retry }: { retry: () => void }) {
  const L = useLabels();
  return <Alert tone="red" action={<Button sm onClick={retry}>{L.retry}</Button>}>{L.stageLookupFailed}</Alert>;
}

// Keyed by link and course selection. A late lookup from an unmounted link
// cannot run the selection effect or replace the learner's newer selection.
function FindStage({ id, courseIds }: { id: string; courseIds: string[] }) {
  const { setCourseId } = useApp();
  const lookup = useAsync(() => courseOfNode(id, courseIds), []);
  useEffect(() => {
    if (lookup.data) setCourseId(lookup.data);
  }, [lookup.data, setCourseId]);

  if (lookup.error) return <LookupError retry={lookup.reload} />;
  return lookup.data === null ? <MissingStage /> : <StageLoading />;
}

function StageView({
  node,
  all,
  graph,
  courseId,
  soft,
  preview,
  reloadRoadmap,
}: {
  node: RoadmapNode;
  all: RoadmapNode[];
  graph: ReturnType<typeof useApp>["graph"];
  courseId?: string;
  /** Soft gating: marking a stage as studied is enough to open the next one. */
  soft: boolean;
  preview: boolean;
  reloadRoadmap: () => Promise<void>;
}) {
  const L = useLabels();
  const toast = useToast();
  const living = useLivingGraph();
  // A stage check cut off by an expired session: reopen it with the answers already given.
  const [resumeCheck] = useState(() => readUnsaved(checkKey(node.id)) !== null);
  const [tab, setTab] = useState<Tab>(resumeCheck ? "practice" : "sources");
  // A panel stays mounted once opened, so switching tabs keeps a half-done practice or upload.
  const [opened, setOpened] = useState<ReadonlySet<Tab>>(() => new Set<Tab>(resumeCheck ? ["sources", "practice"] : ["sources"]));
  useEffect(() => {
    if (resumeCheck) toast(L.answersRestored);
    // Once, when the stage opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const openTab = useCallback((next: Tab) => {
    setTab(next);
    setOpened((prev) => (prev.has(next) ? prev : new Set([...prev, next])));
  }, []);
  const [override, setOverride] = useState<string | undefined>(() => (preview ? previewStatus(node.id) : undefined));
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState<SourceRef | null>(null);
  // Every material opened on this stage (a source, an exercise's or a question's page, an Ask
  // citation) is logged with POST …/open; the log never blocks opening it.
  const openSource = useCallback(
    (s: SourceRef) => {
      recordOpen(node.id);
      setSource(s);
    },
    [node.id],
  );
  const [exCount, setExCount] = useState<number | null>(null);
  const [fileCount, setFileCount] = useState<number | null>(null);
  const [materialsVersion, setMaterialsVersion] = useState(0);

  const { focus } = living;
  useEffect(() => {
    focus(node.id);
    return () => focus(null);
  }, [node.id, focus]);

  const sources = useStageSources(node.id, preview);
  const exercises = useAsync(() => fetchNodeExercises(node.id, 50), [node.id, materialsVersion]);
  const files = useAsync(() => nodeMaterials(node.id), [node.id, materialsVersion]);
  // A goal-first course has a roadmap but no syllabus: 404 is an answer, not a failure.
  const syllabus = useAsync(
    courseId
      ? () =>
          fetchSyllabus(courseId).catch((e: unknown) => {
            if (e instanceof BackendError && e.status === 404) return null;
            throw e;
          })
      : null,
    [courseId],
  );

  // Each progress write (Mark as studied, Undo, a stage check) bumps this; a reply from an
  // older write that lands after a newer one is ignored instead of overwriting it.
  const writes = useRef(0);
  // A successful roadmap refresh is the server's word: a live override gives way to it. The
  // preview has no server, so its override (kept per tab) stays.
  useEffect(() => {
    if (!preview) setOverride(undefined);
  }, [node.status, preview]);

  const status = override ?? node.status;
  // Prefer the server's threshold_pct once loaded; fall back to the shared pass mark before then.
  const [passPct, setPassPct] = useState(DEFAULT_PASS_THRESHOLD_PCT);
  // Mark as studied unlocks once a stage check passed: now (the server's verdict) or before (best score).
  const [checkPassed, setCheckPassed] = useState(
    () => (node.best_test_score ?? -1) >= DEFAULT_PASS_THRESHOLD_PCT,
  );
  const [checkStart, setCheckStart] = useState(resumeCheck ? 1 : 0);
  const testMe = () => {
    openTab("practice");
    setCheckStart((n) => n + 1);
  };
  // The same rule as the roadmap and the graph: known first, a live gate locks open stages.
  const gnode = graph?.nodes.find((n) => n.id === node.id);
  const tone = stageTone(status, gnode?.known, Boolean(node.gate_locked));
  const locked = status === "locked" || Boolean(node.gate_locked && !STUDIED.has(status ?? "") && status !== "verified_passed");
  const week = node.resolved_week ?? node.week;
  const minutes = node.est_minutes ?? node.duration_minutes;

  const outcomes = useMemo(() => {
    const ids = new Set(gnode?.outcome_ids ?? []);
    return (syllabus.data?.learning_outcomes ?? []).filter((o) => ids.has(o.id));
  }, [gnode, syllabus.data]);
  const byId = useMemo(() => new Map(all.filter((n) => n.type !== "milestone").map((n) => [n.id, n])), [all]);
  const edges = (graph?.edges ?? []).filter((e) => e.kind !== "covers");
  const first = edges.filter((e) => e.child_id === node.id).map((e) => byId.get(e.parent_id)).filter((n): n is RoadmapNode => Boolean(n));
  const then = edges.filter((e) => e.parent_id === node.id).map((e) => byId.get(e.child_id)).filter((n): n is RoadmapNode => Boolean(n));

  const exList = exercises.data?.exercises ?? [];
  const practiceN = exCount ?? exercises.data?.total ?? exList.length;
  const filesN = fileCount ?? countStageFiles(files.data ?? []);

  const mark = async (next: "self_marked" | "in_progress") => {
    setBusy(true);
    const seq = ++writes.current;
    try {
      const r = await setStageProgress(node.id, next);
      // A newer write (or a stage check) has the say on screen, but this one still reached the
      // server and may have changed the stage: re-read the roadmap instead of using its reply.
      if (seq !== writes.current) return void reloadRoadmap();
      setOverride(r.status || next);
      toast(next === "self_marked" ? L.markedToast : L.undoneToast);
      void reloadRoadmap();
    } catch (e) {
      toast(errorMessage(e, "Could not save your progress."));
    } finally {
      setBusy(false);
    }
  };

  const onResult = useCallback(
    (r: AssessmentResult) => {
      writes.current++;
      if (typeof r.threshold_pct === "number" && Number.isFinite(r.threshold_pct)) {
        setPassPct(r.threshold_pct);
      }
      if (r.passed) {
        setCheckPassed(true);
        setOverride(r.new_status || "verified_passed");
        toast(L.passedSub);
      } else if (r.new_status) setOverride(r.new_status);
    },
    [toast, L],
  );

  const relLink = (n: RoadmapNode) => {
    const t = stageTone(n.status, graph?.nodes.find((g) => g.id === n.id)?.known, Boolean(n.gate_locked));
    return (
      <a key={n.id} href={href("stage", n.id)}>
        <i className={`dot st-${t}`} style={{ background: "var(--c)" }} aria-hidden="true" />
        {n.title}
      </a>
    );
  };

  const action =
    status === "verified_passed" ? (
      <span className="chip teal">{L.mastered}</span>
    ) : locked ? (
      <Button variant="primary" disabled>
        {L.locked}
      </Button>
    ) : STUDIED.has(status ?? "") ? (
      <Button disabled={busy} onClick={() => void mark("in_progress")}>
        {L.studiedUndo}
      </Button>
    ) : checkPassed ? (
      <Button variant="primary" disabled={busy} onClick={() => void mark("self_marked")}>
        {L.markStudied}
      </Button>
    ) : (
      <>
        <Button variant="primary" onClick={testMe}>
          {L.testMe}
        </Button>
        {soft ? (
          <Button disabled={busy} aria-describedby="st-gate" onClick={() => void mark("self_marked")}>
            {L.markStudied}
          </Button>
        ) : (
          <Button disabled aria-describedby="st-gate" title={L.markGate(passPct)}>
            <svg className="st-lock" viewBox="0 0 16 16" aria-hidden="true">
              <rect x="3.5" y="7" width="9" height="6.5" rx="1.5" />
              <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" />
            </svg>
            {L.markStudied}
          </Button>
        )}
      </>
    );
  const gated = status !== "verified_passed" && !locked && !STUDIED.has(status ?? "") && !checkPassed;

  return (
    <>
      {[exercises, files, syllabus].map((request, index) => request.error && (
        <Alert key={index} tone="red" action={<Button sm onClick={request.reload}>{L.retry}</Button>}>
          {request.error}
        </Alert>
      ))}
      <div className="stage-hero">
        <div>
          <span className="legend">
            <span className={`st-${tone}`}>
              <i className="dot" />
              {status === "verified_passed" ? L.mastered2 : L.status[tone]}
              {status === "self_marked" ? ` · ${L.selfMarked}` : ""}
              {week ? ` · ${L.week(week)}` : ""}
              {minutes ? ` · ${L.min(minutes)}` : ""}
            </span>
          </span>
          <h1 style={{ marginTop: 10 }}>{node.title}</h1>
          <p className="sub">
            {L.sub(week ?? null)} {node.source_page ? <Cite>{L.syllabusPage(node.source_page)}</Cite> : null}
          </p>
        </div>
        <div className="stack st-actions">
          <div className="row">{action}</div>
          {gated && (
            <p id="st-gate" className="faint st-gate">
              {soft ? L.softMark : L.markGate(passPct)}
            </p>
          )}
        </div>
      </div>
      <div className="split">
        <div className="stack">
          <Tabs
            label={L.stage}
            value={tab}
            onChange={openTab}
            tabs={[
              ["sources", L.tabs.sources, sources.items.length],
              ["practice", L.tabs.practice, practiceN],
              ["files", L.tabs.files, filesN],
            ]}
          />
          <div role="tabpanel" aria-label={L.tabs.sources} hidden={tab !== "sources"}>
            {opened.has("sources") && <Sources nodeId={node.id} data={sources} onOpenSource={openSource} onAddFiles={() => openTab("files")} />}
          </div>
          <div role="tabpanel" aria-label={L.tabs.practice} hidden={tab !== "practice"}>
            {opened.has("practice") && (
              <Practice
                nodeId={node.id}
                milestone={node.type === "milestone"}
                locked={locked}
                startCheck={checkStart}
                onResult={onResult}
                onOpenSource={openSource}
                onCount={setExCount}
                onShowSources={() => openTab("sources")}
                onMaterialsChanged={() => {
                  sources.reload();
                  files.reload();
                  setMaterialsVersion((n) => n + 1);
                }}
                materialsVersion={materialsVersion}
                sources={sources.items}
                files={files.data ?? []}
              />
            )}
          </div>
          <div role="tabpanel" aria-label={L.tabs.files} hidden={tab !== "files"}>
            {opened.has("files") && (
              <MyFiles
                nodeId={node.id}
                version={materialsVersion}
                onCount={setFileCount}
                onChanged={() => {
                  sources.reload();
                  setMaterialsVersion((n) => n + 1);
                }}
              />
            )}
          </div>
        </div>
        <aside className="stack">
          {outcomes.length > 0 && (
            <Card>
              <div className="kicker">{L.goals}</div>
              {outcomes.map((o) => (
                <div className="clo" key={o.id}>
                  <span className="mono">{o.code}</span>
                  <span>
                    {o.description} {o.source_page ? <Cite>p.{o.source_page}</Cite> : null}
                  </span>
                </div>
              ))}
            </Card>
          )}
          <Card className="rel">
            <div className="kicker">{L.learnFirst}</div>
            {first.length ? first.map(relLink) : <span className="faint" style={{ fontSize: 13 }}>{L.nothing}</span>}
            <div className="kicker" style={{ marginTop: 12 }}>
              {L.learnNext}
            </div>
            {then.length ? then.map(relLink) : <span className="faint" style={{ fontSize: 13 }}>{L.nothingYet}</span>}
          </Card>
        </aside>
      </div>
      {source && <SourcePage courseId={courseId} source={source} onClose={() => setSource(null)} />}
    </>
  );
}

