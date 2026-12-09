import { LearningGuide } from "../components/LearningGuide";
import { BackendError, call, errorMessage } from "../api/backend";
import {
  fetchRoadmapGraph,
  fetchGraphLayout,
  saveGraphLayout,
  normalizeGraph,
  type RoadmapGraphResponse,
  type NodePosition,
} from "../api/graph";
import {
  readGraphState,
  writeGraphState,
  filterGraphNodes,
  defaultGraphFilters,
} from "../api/graphState";
import { RootRoadmap, type RootCourse } from "./course-setup/RootRoadmap";
import { AccountRoadmap } from "./course-setup/AccountRoadmap";
import type { OwnedCourse } from "./CourseLibrary";
import { tutorial } from "./TutorialCourses";
import { StageDetails } from "./course-setup/StageDetails";
import { NodeQuestionDialog } from "./course-setup/NodeQuestionDialog";
import { SourcePageDialog } from "./course-setup/SourcePageDialog";
import {
  fetchSavedSyllabus,
  syllabusError,
  validateDraft,
} from "../api/syllabus";
import { mockCoreService } from "../api/mockCore";
import { TutorialCourses } from "./TutorialCourses";

import { RoadmapTimeline } from "./course-setup/RoadmapTimeline";
import { SyllabusUpload } from "./course-setup/SyllabusUpload";
import { SyllabusReview } from "./course-setup/SyllabusReview";
import { SyllabusUpdate } from "./course-setup/SyllabusUpdate";
import { latestRoadmapId } from "../api/syllabusUpdate";
import { Modal } from "../components/Modal";
import { GraphCanvas, findCyclePath } from "../components/GraphCanvas";
import { GraphFilterBar, type FilterState } from "../components/GraphFilterBar";
import { GraphListView } from "../components/GraphListView";
import { NodePanel } from "../components/NodePanel";
import { PlacementDialog } from "../components/PlacementDialog";
import { setNodeKnown } from "../api/placement";
import {
  computeTransitiveReduction,
  computeMilestoneScope,
  computeLocalSubgraph,
} from "../api/graph";
import { useEffect, useRef, useState } from "react";
import type { Page } from "../navigation";
import type { Roadmap, RoadmapNode } from "../api/types";

import {
  liveCoreService,
  type CoreService,
  type Edge,
  type SyllabusDraft,
  type RoadmapDraft,
  type UploadOptions,
} from "../api/core";
import "./core-journey.css";

const SELF_EDGE_ERROR = "A stage cannot be linked to itself.";

const DRAFT_PREFIX = "pathly.syllabusDraft.";
const draftKey = (courseId: string) => DRAFT_PREFIX + courseId;
/** Sign-out forgets every kept draft, so the next account in this tab never sees one. */
export function forgetSyllabusDrafts() {
  try {
    for (const key of Object.keys(sessionStorage))
      if (key.startsWith(DRAFT_PREFIX)) sessionStorage.removeItem(key);
  } catch {
    // Storage blocked: nothing was kept.
  }
}
const confirmingKey = (courseId: string) => draftKey(courseId) + ":confirming";
function store(key: string, value: string | null) {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    // Storage blocked or full: the draft still lives in this view.
  }
}
function confirmingNow(courseId: string) {
  try {
    return sessionStorage.getItem(confirmingKey(courseId)) !== null;
  } catch {
    return false;
  }
}
function keptDraft(courseId: string): SyllabusDraft | null {
  try {
    return JSON.parse(sessionStorage.getItem(draftKey(courseId)) || "null");
  } catch {
    return null;
  }
}

const title = (node: RoadmapNode | undefined) =>
  node?.title || "Untitled stage";
export function CoreJourney({
  k12 = false,
  page,
  go,
  mock = false,
  courseId,
  courseTitle,
  onOpenCourse,
  onRoadmapCourse,
  resumeSyllabus = false,
}: {
  k12?: boolean;
  page: Page;
  go: (p: Page) => void;
  mock?: boolean;
  courseId?: string;
  courseTitle?: string;
  onOpenCourse?: (
    course: OwnedCourse,
    roadmapId?: string,
    resume?: boolean,
  ) => void;
  /** The course that owns the shown roadmap, e.g. one restored from a kg_roadmap link. */
  onRoadmapCourse?: (courseId: string | undefined) => void;
  resumeSyllabus?: boolean;
}) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const service: CoreService = mock ? mockCoreService : liveCoreService;
  const [draft, setDraft] = useState<SyllabusDraft | null>(null);
  // What the draft was parsed from, so "Parse with AI" re-parses the same upload.
  const [lastUpload, setLastUpload] = useState<{
    file: File | string;
    options?: UploadOptions;
  } | null>(null);
  const [roadmap, setRoadmap] = useState<RoadmapDraft | null>(null);
  const roadmapCourse = roadmap?.course_id || undefined;
  useEffect(() => onRoadmapCourse?.(roadmapCourse), [roadmapCourse, onRoadmapCourse]);
  const [stage, setStage] = useState<
    "upload" | "review" | "update" | "plan" | "complete"
  >("upload");
  // The course's roadmap a confirmed syllabus updates in place (#230).
  const [updateRoadmapId, setUpdateRoadmapId] = useState<string | null>(null);
  const [roadmapApproved, setRoadmapApproved] = useState(false);
  const [tutorialEnrolled, setTutorialEnrolled] = useState(false);
  const [removeCourse, setRemoveCourse] = useState(false);
  const [roadmapTab, setRoadmapTab] = useState<"timeline" | "graph">(
    new URLSearchParams(location.search).has("kg_roadmap")
      ? "graph"
      : "timeline",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [parent, setParent] = useState("");
  const [child, setChild] = useState("");
  const [edgeError, setEdgeError] = useState("");
  const [graphLoadError, setGraphLoadError] = useState("");
  const [layoutLoadError, setLayoutLoadError] = useState("");
  const [graphLayoutMode, setGraphLayoutMode] = useState<"week" | "force">(
    () => readGraphState().layout,
  );
  const [selectedGraphNodeId, setSelectedGraphNodeId] = useState<string | null>(
    () => readGraphState().selected,
  );
  const [highlightedIds, setHighlightedIds] = useState<string[]>([]);
  const [questionNode, setQuestionNode] = useState<string | null>(null);
  const [stageNodeId, setStageNodeId] = useState<string | null>(null);
  const [materialPage, setMaterialPage] = useState<{
    sourceId: string;
    page: number;
  } | null>(null);
  const [schedulingNode, setSchedulingNode] = useState<string | null>(null);
  const [nodePanelOpen, setNodePanelOpen] = useState(true);
  const selectGraphNode = (id: string | null) => {
    setQuestionNode(null);
    setHighlightedIds([]);
    setSelectedGraphNodeId(id);
    setNodePanelOpen(Boolean(id));
  };
  const [filters, setFilters] = useState<FilterState>(
    () => readGraphState().filters,
  );
  const [fullGraph, setFullGraph] = useState<RoadmapGraphResponse | null>(null);
  const [positions, setPositions] = useState<NodePosition[]>([]);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphReload, setGraphReload] = useState(0);
  const [layoutLoadRetry, setLayoutLoadRetry] = useState(0);
  const [placementOpen, setPlacementOpen] = useState(false);
  const baseFallbackEdges = roadmap?.edges || [];
  const fallbackCoversEdges = (roadmap?.nodes || []).flatMap((n) =>
    n.type === "milestone" && Array.isArray(n.covers)
      ? n.covers
          .filter(
            (topicId) =>
              topicId !== n.id &&
              !baseFallbackEdges.some(
                (e) => e.parent_id === topicId && e.child_id === n.id,
              ),
          )
          .map((topicId) => ({
            parent_id: topicId,
            child_id: n.id,
            kind: "covers" as const,
            origin: "milestone_covers" as const,
            confidence: 1,
          }))
      : [],
  );
  const fallbackGraph = normalizeGraph({
    nodes: (roadmap?.nodes || []).map((n) => ({
      ...n,
      est_minutes: n.est_minutes ?? undefined,
    })),
    edges: [...baseFallbackEdges, ...fallbackCoversEdges],
  });
  const graphData = fullGraph || fallbackGraph;
  useEffect(() => {
    const restore = () => {
      const state = readGraphState();
      setFilters(state.filters);
      setSelectedGraphNodeId(state.selected);
      setNodePanelOpen(Boolean(state.selected));
      setGraphLayoutMode(state.layout);
    };
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  useEffect(() => {
    let cancelled = false;
    const id = new URLSearchParams(location.search).get("kg_roadmap");
    if (!id) return;
    const restore = async () => {
      try {
        const saved = mock
          ? JSON.parse(
              sessionStorage.getItem("pathly.preview.graph." + id) || "null",
            )
          : await call<RoadmapDraft>(`/roadmaps/${encodeURIComponent(id)}`);
        if (!saved) return;
        if (!mock)
          saved.edges = await call<Edge[]>(
            `/roadmaps/${encodeURIComponent(id)}/edges`,
          );
        if (!cancelled) {
          setRoadmap({
            ...saved,
            overloaded_weeks: saved.overloaded_weeks || [],
          });
          setRoadmapApproved(true);
          setStage(location.hash === "#roadmap" ? "complete" : "plan");
          setRoadmapTab("graph");
        }
      } catch (e) {
        if (!cancelled)
          setError(
            errorMessage(e, "Could not restore roadmap."),
          );
      }
    };
    void restore();
    return () => {
      cancelled = true;
    };
  }, [mock]);
  const layoutQueue = useRef<Promise<void>>(Promise.resolve());
  const layoutVersion = useRef(0);
  const [failedLayout, setFailedLayout] = useState<NodePosition[] | null>(null);
  const [layoutError, setLayoutError] = useState("");
  useEffect(() => {
    // Ignore save responses from a course that is no longer open; fetch
    // effects below drop stale responses through their cleanup flag.
    ++layoutVersion.current;
    setFullGraph(null);
    setPositions([]);
    setGraphLoadError("");
    setLayoutLoadError("");
    setFailedLayout(null);
    setLayoutError("");
    setEdgeError("");
    setParent("");
    setChild("");
  }, [roadmap?.id]);
  useEffect(() => {
    if (!roadmap || roadmapTab !== "graph" || mock) return;
    let cancelled = false;
    setGraphLoading(true);
    setGraphLoadError("");
    fetchRoadmapGraph(roadmap.id)
      .then((data) => {
        if (!cancelled) setFullGraph(data);
      })
      .catch((e) => {
        if (!cancelled)
          setGraphLoadError(
            errorMessage(e, "Could not load graph."),
          );
      })
      .finally(() => {
        if (!cancelled) setGraphLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [roadmap?.id, roadmapTab, mock, graphReload, roadmap?.edges]);
  // Loaded apart from the graph so a layout failure still shows the graph.
  useEffect(() => {
    if (!roadmap || roadmapTab !== "graph" || mock) return;
    let cancelled = false;
    setLayoutLoadError("");
    fetchGraphLayout(roadmap.id)
      .then((layout) => {
        if (!cancelled) setPositions(layout);
      })
      .catch((e) => {
        if (cancelled) return;
        setPositions([]);
        setLayoutLoadError(
          errorMessage(e, "Could not load saved layout."),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [roadmap?.id, roadmapTab, mock, layoutLoadRetry]);
  const persistLayout = (layout: NodePosition[]) => {
    if (!roadmap) return;
    const id = roadmap.id,
      version = ++layoutVersion.current;
    const mergedLayout = [
      ...positions.filter((p) => !layout.some((n) => n.node_id === p.node_id)),
      ...layout,
    ];
    setPositions(mergedLayout);
    setLayoutError("");
    layoutQueue.current = layoutQueue.current
      .catch(() => {})
      .then(async () => {
        try {
          if (mock)
            sessionStorage.setItem(
              "pathly.preview.layout." + id,
              JSON.stringify(mergedLayout),
            );
          else await saveGraphLayout(id, layout);
          if (version === layoutVersion.current) {
            setFailedLayout(null);
            setLayoutError("");
          }
        } catch (e) {
          if (version === layoutVersion.current) {
            setFailedLayout(layout);
            setLayoutError(
              errorMessage(e, "Could not save layout."),
            );
          }
        }
      });
  };
  useEffect(() => {
    if (mock && roadmap) {
      try {
        setPositions(
          JSON.parse(
            sessionStorage.getItem("pathly.preview.layout." + roadmap.id) ||
              "[]",
          ),
        );
      } catch {
        setPositions([]);
      }
    }
  }, [mock, roadmap?.id]);
  // Filtered nodes and edges for Knowledge Graph (Issue #110). Every view is derived
  // here from the one full-graph fetch: reducing after filtering keeps a -> c when a
  // filter hides the b of a -> b -> c, which a server-reduced edge list would lose.
  const filteredGraphData = (() => {
    if (!roadmap) return { nodes: [], edges: [] };

    let candidateNodes = graphData.nodes;
    let candidateEdges = graphData.edges;

    // 1. Milestone scope filter (Exam prep: "Up to milestone")
    if (filters.selectedMilestone) {
      const scope = computeMilestoneScope(
        filters.selectedMilestone,
        graphData.nodes,
        graphData.edges,
      );
      candidateNodes = candidateNodes.filter((n) => scope.has(n.id));
      candidateEdges = candidateEdges.filter(
        (e) => scope.has(e.parent_id) && scope.has(e.child_id),
      );
    }

    // 2. Local graph filter
    if (filters.isLocalGraph && selectedGraphNodeId) {
      const localResult = computeLocalSubgraph(
        selectedGraphNodeId,
        filters.localDepth,
        "both",
        candidateNodes,
        candidateEdges,
      );
      candidateNodes = candidateNodes.filter((n) =>
        localResult.nodeIds.has(n.id),
      );
      candidateEdges = localResult.edges;
    }

    candidateNodes = filterGraphNodes(candidateNodes, filters);

    const validNodeIds = new Set(candidateNodes.map((n) => n.id));
    candidateEdges = candidateEdges.filter(
      (e) => validNodeIds.has(e.parent_id) && validNodeIds.has(e.child_id),
    );

    // 6. Hide soft edges
    if (filters.hideSoftEdges) {
      candidateEdges = candidateEdges.filter((e) => e.kind !== "soft");
    }

    // 7. Transitive reduction
    if (filters.transitiveReduction) {
      candidateEdges = computeTransitiveReduction(
        candidateNodes,
        candidateEdges,
      );
    }

    return {
      nodes: candidateNodes.map((n) => ({
        ...n,
        ...positions.find((p) => p.node_id === n.id),
      })),
      edges: candidateEdges,
    };
  })();

  const selectedBase = roadmap?.nodes.find((n) => n.id === selectedGraphNodeId);
  const selectedMeta = graphData.nodes.find(
    (n) => n.id === selectedGraphNodeId,
  );
  const selectedSyllabusPage =
    selectedMeta?.source_pages?.[0] ??
    (selectedBase && draft
      ? (draft.weeks.find((w) => w.week === selectedBase.week)?.source_page ??
        draft.outcomes.find((o) => o.description === selectedBase.title)
          ?.source_page ??
        draft.assessments.find((a) => a.name === selectedBase.title)
          ?.source_page ??
        draft.outcomes[0]?.source_page)
      : undefined);
  const selectedNodeObj = selectedBase
    ? {
        ...selectedBase,
        outcome_ids: selectedMeta?.outcome_ids,
        syllabus_page: selectedSyllabusPage,
        status:
          (
            {
              mastered: "done",
              review_due: "needs_review",
              in_progress: "in_progress",
              locked: "locked",
              available: "available",
            } as Record<string, import("../api/core").NodeStatus>
          )[selectedMeta?.status || ""] || selectedBase.status,
      }
    : null;
  useEffect(() => {
    if (roadmapTab !== "graph" || !roadmap) return;
    writeGraphState(filters, selectedGraphNodeId, graphLayoutMode);
    const url = new URL(location.href);
    url.searchParams.set("kg_roadmap", roadmap.id);
    history.replaceState(null, "", url);
    if (mock)
      sessionStorage.setItem(
        "pathly.preview.graph." + roadmap.id,
        JSON.stringify(roadmap),
      );
  }, [
    roadmapTab,
    filters,
    selectedGraphNodeId,
    graphLayoutMode,
    roadmap,
    mock,
  ]);
  const [weekly, setWeekly] = useState(300);
  const [daily, setDaily] = useState(120);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [plan, setPlan] = useState<Awaited<
    ReturnType<CoreService["schedule"]>
  > | null>(null);
  const [sourcePage, setSourcePage] = useState<number | null>(null);
  useEffect(() => {
    headingRef.current?.focus();
  }, [stage]);
  useEffect(() => {
    if (error) errorRef.current?.focus();
  }, [error]);
  const warnings = draft ? validateDraft(draft) : [];
  const blocked = warnings.some((w) => w.blocking);
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(syllabusError(e));
    } finally {
      setBusy(false);
    }
  };
  const load = (file: File | string, options?: UploadOptions) => {
    if (busy) return;
    void run(async () => {
      const result = await service.upload(file, {
        ...options,
        courseId: draft?.course_id || roadmap?.course_id || courseId,
      });
      // A retry parses the stored file: re-uploading would extract it again and
      // replace its pages before the model is even asked.
      setLastUpload({
        file,
        options:
          typeof file === "string"
            ? options
            : { ...options, storedAs: result.file_name },
      });
      setDraft(result);
      setRoadmap(null);
      setRoadmapApproved(false);
      setPlan(null);
      setStage("review");
    });
  };
  // The server keeps confirmed syllabi only, so an unconfirmed draft is kept per course
  // in this tab: reopening the course or reloading brings it back (#290).
  useEffect(() => {
    if (mock || !courseId || !draft) return;
    try {
      if (draft.status === "confirmed") sessionStorage.removeItem(draftKey(courseId));
      else sessionStorage.setItem(draftKey(courseId), JSON.stringify(draft));
    } catch {
      // Storage blocked or full: the draft still lives in this view.
    }
  }, [mock, courseId, draft]);
  useEffect(() => {
    if (
      mock ||
      !courseId ||
      new URLSearchParams(location.search).has("kg_roadmap")
    )
      return;
    const kept = keptDraft(courseId);
    const restore = (d: SyllabusDraft) => {
      setDraft(d);
      setStage("review");
    };
    // A kept draft is newer than the saved syllabus, even a replacement upload, unless
    // its confirm was in flight: then the server's copy wins if it has one (#290).
    if (kept && !confirmingNow(courseId)) return restore(kept);
    if (!kept && !resumeSyllabus) return;
    let cancelled = false;
    setBusy(true);
    fetchSavedSyllabus(courseId)
      .then((saved) => {
        if (!cancelled) restore(saved);
      })
      .catch((e) => {
        if (cancelled) return;
        if (kept) restore(kept);
        // A new course has no syllabus yet. Other errors must remain visible.
        if (!(e instanceof BackendError && e.status === 404)) setError(syllabusError(e));
      })
      .finally(() => {
        store(confirmingKey(courseId), null);
        if (!cancelled) setBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mock, courseId, resumeSyllabus]);
  const update = (change: Partial<SyllabusDraft>) =>
    setDraft(
      (current) => current && { ...current, ...change, status: "draft" },
    );
  const confirm = () => {
    if (!draft || blocked) return;
    void run(async () => {
      // The kept draft stays until the save succeeds, marked as being confirmed: a reload
      // mid-save then prefers the server's copy if the save landed, so it is never
      // created twice and never lost (#290).
      // shortcut: a replacement whose save failed during that reload reopens as the
      // older saved syllabus; stamp drafts with a version if that ever matters.
      const flag = !mock && courseId ? confirmingKey(courseId) : "";
      if (flag) store(flag, "1");
      try {
        setDraft(await service.confirm(draft));
      } finally {
        if (flag) store(flag, null);
      }
    });
  };
  const generate = () => {
    if (!draft || draft.status !== "confirmed") return;
    void run(async () => {
      // A course that already has a roadmap is updated, so its progress is kept.
      const existing =
        mock || !draft.course_id ? null : await latestRoadmapId(draft.course_id);
      if (existing) {
        setUpdateRoadmapId(existing);
        setStage("update");
        return;
      }
      setRoadmap(await service.generate(draft.id, draft.course_id));
      setStage("plan");
    });
  };
  const loadUpdatedRoadmap = async (updated: Roadmap) => {
    const edges = await call<Edge[]>(
      `/roadmaps/${encodeURIComponent(updated.id)}/edges`,
    );
    setRoadmap({ ...updated, edges, overloaded_weeks: [] });
    setRoadmapApproved(true);
  };
  // Loaded even when no change was applied, so the Roadmap page has it to show.
  const openUpdatedRoadmap = (id: string) =>
    void run(async () => {
      await loadUpdatedRoadmap(
        await call<Roadmap>(`/roadmaps/${encodeURIComponent(id)}`),
      );
      go("Roadmap");
    });
  const editCourse = () => {
    if (busy) return;
    void run(async () => {
      if (!draft) {
        if (!roadmap?.course_id)
          throw new Error(
            "This roadmap does not have course information to open the syllabus. Reopen the course from the backend.",
          );
        setDraft(await fetchSavedSyllabus(roadmap.course_id));
      }
      setStage("review");
      go("Library");
    });
  };
  const approveRoadmap = () => {
    if (!draft || weekly < 25 || weekly > 10080) return;
    void run(async () => {
      if (!roadmap) return;
      setRoadmap(await service.save(roadmap));
      setRoadmapApproved(true);
      setStage("complete");
    });
  };
  const nodeLabel = (id: string) =>
    roadmap?.nodes.find((n) => n.id === id)?.title || id;
  const formatCycleMessage = (path: string[]) =>
    `Creates a prerequisite cycle (${path.map(nodeLabel).join(" → ")}); remove an edge.`;
  /** Why `parentId -> childId` is refused, checked against every edge including milestone covers. */
  const edgeProblem = (parentId: string, childId: string) => {
    if (parentId === childId) return SELF_EDGE_ERROR;
    const cycle = findCyclePath(graphData.edges, parentId, childId);
    return cycle ? formatCycleMessage(cycle) : "";
  };
  const addEdge = (parentId: string, childId: string) => {
    if (!roadmap) return false;
    const problem = edgeProblem(parentId, childId);
    setEdgeError(problem);
    if (problem) return false;
    if (
      !roadmap.edges.some(
        (e) => e.parent_id === parentId && e.child_id === childId,
      )
    )
      setRoadmap({
        ...roadmap,
        edges: [
          ...roadmap.edges,
          {
            parent_id: parentId,
            child_id: childId,
            kind: "strict",
            origin: "user",
            confidence: 1,
          },
        ],
      });
    return true;
  };
  const createGraphEdge = async (p: string, c: string) => {
    if (!roadmap || !p || !c) return false;
    if (p === c) throw new Error(SELF_EDGE_ERROR);
    if (mock) return addEdge(p, c);
    const path = findCyclePath(graphData.edges, p, c);
    // Shaped like the server's 409 so the canvas highlights the refused cycle.
    if (path) throw new BackendError(409, "cycle", { code: "cycle", path });
    const id = roadmap.id;
    const edge = await call<Edge>(
      `/roadmaps/${encodeURIComponent(id)}/graph/edges`,
      {
        method: "POST",
        body: JSON.stringify({ parent_id: p, child_id: c, kind: "strict" }),
      },
    );
    setRoadmap((current) =>
      current && current.id === id
        ? {
            ...current,
            edges: current.edges.some(
              (e) => e.parent_id === p && e.child_id === c,
            )
              ? current.edges
              : [...current.edges, edge],
          }
        : current,
    );
    setEdgeError("");
    return true;
  };
  const submitEdgeForm = () => {
    if (!roadmap || !parent || !child || busy) return;
    if (!roadmapApproved || mock) {
      addEdge(parent, child);
      return;
    }
    const problem = edgeProblem(parent, child);
    setEdgeError(problem);
    if (problem) return;
    void (async () => {
      setBusy(true);
      setEdgeError("");
      try {
        await createGraphEdge(parent, child);
      } catch (err) {
        setEdgeError(
          err instanceof BackendError && err.detail?.path
            ? formatCycleMessage(err.detail.path)
            : syllabusError(err),
        );
      } finally {
        setBusy(false);
      }
    })();
  };
  const removeEdge = (edge: Edge) => {
    if (!roadmap) return;
    const id = roadmap.id;
    setEdgeError("");
    void run(async () => {
      if (roadmapApproved && !mock)
        await call(
          `/roadmaps/${encodeURIComponent(id)}/graph/edges/${encodeURIComponent(edge.parent_id)}/${encodeURIComponent(edge.child_id)}`,
          { method: "DELETE" },
        );
      setRoadmap((current) =>
        current?.id === id
          ? {
              ...current,
              edges: current.edges.filter(
                (e) =>
                  e.parent_id !== edge.parent_id ||
                  e.child_id !== edge.child_id,
              ),
            }
          : current,
      );
    });
  };
  const schedule = () => {
    if (
      !roadmap ||
      busy ||
      !Number.isInteger(weekly) ||
      weekly < 25 ||
      weekly > 10080 ||
      !Number.isInteger(daily) ||
      daily < 25 ||
      daily > 1440
    )
      return;
    void run(async () => {
      await service.save(roadmap);
      setPlan(await service.schedule(roadmap.id, weekly, daily));
      setScheduleOpen(false);
      go("Schedule");
    });
  };
  // Practice nodes take no prerequisites; topics and milestones do.
  const edgeNodeOptions = (roadmap?.nodes || [])
    .filter((n) => n.type === "topic" || n.type === "milestone")
    .map((n) => (
      <option value={n.id} key={n.id}>
        {n.title} · {n.type === "milestone" ? "Milestone" : "Topic"}
        {n.week ? ` (Week ${n.week})` : ""}
      </option>
    ));
  const hiddenSelectedNode =
    selectedGraphNodeId &&
    !filteredGraphData.nodes.some((n) => n.id === selectedGraphNodeId)
      ? graphData.nodes.find((n) => n.id === selectedGraphNodeId) || null
      : null;
  const clearGraphFilters = () =>
    setFilters((f) => ({ ...defaultGraphFilters, viewMode: f.viewMode }));
  const revealSelectedNode = () => {
    if (!selectedGraphNodeId) return;
    clearGraphFilters();
    setNodePanelOpen(true);
  };
  const sourceChip = (page?: number) =>
    page ? (
      <button
        type="button"
        className="core-citation"
        onClick={() => setSourcePage(page)}
      >
        p. {page}
      </button>
    ) : (
      <span className="core-no-source">No source page</span>
    );
  const courseName =
    draft?.course?.title?.value?.toString() ||
    roadmap?.title ||
    courseTitle ||
    draft?.file_name ||
    "Your course";
  const showingRoadmap =
    (page === "Library" && stage === "plan") ||
    (page === "Roadmap" && roadmapApproved);
  return (
    <div className="core-journey">
      {stageNodeId && roadmap?.nodes.find((n) => n.id === stageNodeId) && (
        <StageDetails
          node={{
            ...roadmap.nodes.find((n) => n.id === stageNodeId)!,
            outcome_ids: graphData.nodes.find((n) => n.id === stageNodeId)
              ?.outcome_ids,
          }}
          live={!mock && roadmapApproved}
          onClose={() => setStageNodeId(null)}
          onOpenMaterialPage={
            roadmap.course_id || draft?.course_id
              ? (sourceId, page) => setMaterialPage({ sourceId, page })
              : undefined
          }
          onSchedule={
            roadmapApproved
              ? () => {
                  setStageNodeId(null);
                  setSchedulingNode(stageNodeId);
                  setScheduleOpen(true);
                }
              : undefined
          }
        />
      )}
      {showingRoadmap && questionNode && selectedNodeObj?.id === questionNode && (
        <NodeQuestionDialog key={questionNode} node={selectedNodeObj}
          onOpenPage={roadmap?.course_id || draft?.course_id ? (sourceId, page) => setMaterialPage({ sourceId, page }) : undefined}
          onClose={() => { setQuestionNode(null); setNodePanelOpen(true); }} />
      )}
      {materialPage && (roadmap?.course_id || draft?.course_id) && (
        <SourcePageDialog
          courseId={(roadmap?.course_id || draft?.course_id)!}
          sourceId={materialPage.sourceId}
          page={materialPage.page}
          onClose={() => setMaterialPage(null)}
        />
      )}

      {page === "Roadmap" && !mock && (
        <AccountRoadmap
          current={roadmapApproved ? roadmap : null}
          onOpen={onOpenCourse}
        />
      )}
      {page === "Roadmap" && mock && (
        <RootRoadmap
          courses={
            [
              ...(tutorialEnrolled
                ? [
                    {
                      id: tutorial.id,
                      title: tutorial.title,
                      nodes: tutorial.lessons.map((lesson, i) => ({
                        id: `tutorial-${i}`,
                        title: lesson.title,
                        description: lesson.text,
                        minutes: 2,
                      })),
                    },
                  ]
                : []),
              ...(roadmapApproved && roadmap
                ? [
                    {
                      id: roadmap.id,
                      title: courseName,
                      edges: roadmap.edges,
                      nodes: roadmap.nodes.map((n) => ({
                        id: n.id,
                        week: n.week,
                        covers: n.covers,
                        title: n.title,
                        minutes:
                          n.est_minutes ?? n.duration_minutes ?? undefined,
                        status: n.status,
                        description: `${n.title}${n.week ? ` · Week ${n.week}` : ""}. ${n.type === "milestone" ? "Assessment milestone." : "A learning checkpoint from your reviewed syllabus."}`,
                      })),
                    },
                  ]
                : []),
            ] satisfies RootCourse[]
          }
        />
      )}
      {(page === "Sources" || page === "Roadmap") && (
        <TutorialCourses
          key={mock ? "preview" : "live"}
          location={page === "Sources" ? "library" : "roadmap"}
          mock={mock}
          onEnrollmentChange={setTutorialEnrolled}
        />
      )}
      {page === "Roadmap" && roadmapApproved && (
        <section className="card core-panel">
          <h2>{courseName}</h2>
          <p>User-created · Personal syllabus and roadmap</p>
          <div className="core-actions">
            <button disabled={busy} onClick={editCourse}>
              Edit course syllabus
            </button>
            <button disabled={!mock} onClick={() => setRemoveCourse(true)}>
              Remove course
            </button>
          </div>
          {!mock && (
            <p>
              The API does not support removing roadmap membership while
              retaining personal course data.
            </p>
          )}
        </section>
      )}
      {removeCourse && (
        <Modal
          title={`Remove ${draft?.file_name || "your course"}?`}
          onClose={() => setRemoveCourse(false)}
        >
          <p>
            This removes this user-created course from the preview Roadmap. Its
            syllabus remains available in Courses for editing. It will not be
            added to the prepared Library catalog. No underlying course data is
            deleted.
          </p>
          <div className="core-actions">
            <button autoFocus onClick={() => setRemoveCourse(false)}>
              Cancel
            </button>
            <button
              onClick={() => {
                setRoadmapApproved(false);
                setStage("review");
                setRemoveCourse(false);
                setPlan(null);
              }}
            >
              Remove
            </button>
          </div>
        </Modal>
      )}

      {page === "Library" && (
        <div className="page-heading">
          <h1 ref={headingRef} tabIndex={-1}>
            {
              {
                upload: "Add a syllabus to your course",
                review: "Review your syllabus",
                update: "Update your roadmap",
                plan: "Your learning roadmap",
                complete: "Your roadmap is ready",
              }[stage]
            }
          </h1>
        </div>
      )}
      {error && (
        <div
          role="alert"
          tabIndex={-1}
          ref={errorRef}
          className="card core-error"
        >
          {error}
        </div>
      )}
      {busy && (
        <div role="status" className="card">
          Processing…
        </div>
      )}
      {busy && page === "Library" && (
        <progress aria-label="Syllabus processing progress" max="100" />
      )}
      {sourcePage !== null && (
        <Modal
          title={`${draft?.file_name} · p. ${sourcePage}`}
          onClose={() => setSourcePage(null)}
        >
          <p style={{ whiteSpace: "pre-wrap" }}>
            {draft?.source_pages?.[sourcePage] ||
              "The server has not provided source page content for this syllabus."}
          </p>
          <button onClick={() => setSourcePage(null)}>Close</button>
        </Modal>
      )}
      {!mock && (page === "Library" || (page === "Roadmap" && roadmapApproved)) && <LearningGuide step={stage==="upload"?2:stage==="review"?3:stage==="plan"&&page==="Library"?4:5} />}
      {page === "Library" && stage !== "complete" && (
        <div
          className="core-setup-progress"
          aria-label="Course setup progress"
        >
          <strong>
            COURSE SETUP / STEP{" "}
            {stage === "upload" ? 1 : stage === "review" ? 2 : 3} / 3
          </strong>
          <div>
            <span className={stage === "upload" ? "active" : "finished"} />
            <span
              className={
                stage === "review"
                  ? "active"
                  : stage === "plan"
                    ? "finished"
                    : ""
              }
            />
            <span className={stage === "plan" ? "active" : ""} />
          </div>
        </div>
      )}
      {page === "Library" &&
        (stage === "upload" ? (
          <SyllabusUpload busy={busy} mock={mock} courseName={courseTitle} onUpload={load} />
        ) : stage === "review" ? (
          draft && (
            <SyllabusReview
              k12={k12}
              draft={draft}
              update={update}
              warnings={warnings}
              blocked={blocked}
              busy={busy}
              mock={mock}
              confirm={confirm}
              generate={generate}
              onBack={() => setStage("upload")}
              sourceChip={sourceChip}
              onParseWithAi={
                mock || !lastUpload
                  ? undefined
                  : () =>
                      load(lastUpload.file, { ...lastUpload.options, ai: true })
              }
            />
          )
        ) : stage === "update" ? (
          updateRoadmapId && (
            <SyllabusUpdate
              roadmapId={updateRoadmapId}
              onRoadmap={(updated) => void run(() => loadUpdatedRoadmap(updated))}
              onBack={() => setStage("review")}
              onDone={() => openUpdatedRoadmap(updateRoadmapId)}
            />
          )
        ) : stage === "complete" ? (
          <section className="card core-panel core-complete" role="status">
            <span className="core-kicker">COMPLETED</span>
            <h2>Your roadmap is ready</h2>
            <p>
              You can return to your course page or open the roadmap to start
              studying.
            </p>
            <div className="core-actions">
              <button onClick={() => setStage("upload")}>Back to course</button>
              <button className="primary-action" onClick={() => go("Roadmap")}>
                View roadmap →
              </button>
            </div>
          </section>
        ) : null)}
      {page === "Roadmap" && !roadmapApproved && !tutorialEnrolled && (
        <section className="card core-panel">
          <h2>No approved roadmap yet</h2>
          <p>Complete the three setup steps in the Courses tab.</p>
          <button onClick={() => go("Library")}>Open course setup</button>
        </section>
      )}
      {showingRoadmap && (
        <>
          <section className="card core-panel">
            <span className="core-kicker">S5 · Roadmap</span>
            <h2>
              {stage === "plan" && page === "Library"
                ? "Approve proposed roadmap"
                : "Weekly roadmap"}
            </h2>
            {page === "Library" && (
              <p className="core-warning">
                Review prerequisite order, assessment milestones, and duration
                before confirming.
              </p>
            )}
          </section>
          {!roadmap ? (
            <section className="card core-panel">
              <h3>No roadmap yet</h3>
              <p>Confirm your syllabus to generate a roadmap.</p>
              <button onClick={() => go("Library")}>Open syllabus</button>
            </section>
          ) : (
            <>
              {(roadmap.overloaded_weeks.length > 0 ||
                roadmap.nodes.some(
                  (n) =>
                    roadmap.nodes
                      .filter((x) => x.week === n.week)
                      .reduce(
                        (sum, x) =>
                          sum + (x.est_minutes ?? x.duration_minutes ?? 0),
                        0,
                      ) > weekly,
                )) && (
                <p className="card core-warning" role="alert">
                  Some weeks exceed your study time budget. Review durations
                  before scheduling.
                </p>
              )}
              <div
                className="core-tabs"
                role="tablist"
                aria-label="Roadmap view"
                onKeyDown={(e) => {
                  if (
                    ["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)
                  ) {
                    e.preventDefault();
                    const next =
                      e.key === "Home"
                        ? "timeline"
                        : e.key === "End"
                          ? "graph"
                          : roadmapTab === "timeline"
                            ? "graph"
                            : "timeline";
                    setRoadmapTab(next);
                    (
                      e.currentTarget.querySelectorAll("button")[
                        next === "timeline" ? 0 : 1
                      ] as HTMLButtonElement
                    ).focus();
                  }
                }}
              >
                <button
                  role="tab"
                  tabIndex={roadmapTab === "timeline" ? 0 : -1}
                  aria-selected={roadmapTab === "timeline"}
                  onClick={() => setRoadmapTab("timeline")}
                >
                  Weekly
                </button>
                <button
                  role="tab"
                  tabIndex={roadmapTab === "graph" ? 0 : -1}
                  aria-selected={roadmapTab === "graph"}
                  onClick={() => setRoadmapTab("graph")}
                >
                  Prerequisite graph
                </button>
              </div>
              {roadmapTab === "timeline" ? (
                <RoadmapTimeline
                  roadmap={roadmap}
                  draft={draft}
                  weekly={weekly}
                  onWeeklyChange={setWeekly}
                  live={roadmapApproved && !mock}
                />
              ) : (
                <section className="card core-panel">
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: "12px",
                    }}
                  >
                    <h3>Course Knowledge Graph</h3>
                    {!mock && (
                      <button
                        type="button"
                        className="button"
                        onClick={() => setPlacementOpen(true)}
                      >
                        Placement check
                      </button>
                    )}
                  </div>
                  {placementOpen && (
                    <PlacementDialog
                      roadmapId={roadmap.id}
                      onClose={() => setPlacementOpen(false)}
                      onFinished={() => setGraphReload((n) => n + 1)}
                    />
                  )}
                  {graphLoading && (
                    <div
                      role="status"
                      aria-label="Loading course graph…"
                      className="core-graph-loading"
                    />
                  )}
                  {graphLoadError && (
                    <div role="status" className="core-error core-graph-banner">
                      <span>{graphLoadError}</span>
                      <button
                        type="button"
                        onClick={() => setGraphReload((n) => n + 1)}
                      >
                        Retry graph loading
                      </button>
                    </div>
                  )}
                  {layoutLoadError && (
                    <div role="status" className="core-warning core-graph-banner">
                      <span>
                        Could not load the saved layout ({layoutLoadError}). Showing the default layout.
                      </span>
                      <button
                        type="button"
                        onClick={() => setLayoutLoadRetry((n) => n + 1)}
                      >
                        Retry loading layout
                      </button>
                    </div>
                  )}
                  {layoutError && (
                    <div role="status" className="core-warning core-graph-banner">
                      <span>Could not save layout ({layoutError}).</span>
                      {failedLayout && (
                        <button
                          type="button"
                          onClick={() => void persistLayout(failedLayout)}
                        >
                          Retry saving layout
                        </button>
                      )}
                    </div>
                  )}
                  <GraphFilterBar
                    nodes={graphData.nodes}
                    filters={filters}
                    onChange={setFilters}
                    onSelectNode={selectGraphNode}
                    visibleCount={filteredGraphData.nodes.length}
                    totalCount={graphData.nodes.length}
                    hiddenSelectedNode={hiddenSelectedNode}
                    onRevealSelected={revealSelectedNode}
                  />
                  {!filteredGraphData.nodes.length &&
                    (graphData.nodes.length > 0 ? (
                      <div role="status" className="core-graph-empty">
                        <span>
                          No stages match these filters (0/{graphData.nodes.length} shown).
                        </span>{" "}
                        <button type="button" onClick={clearGraphFilters}>
                          Show all stages
                        </button>
                      </div>
                    ) : (
                      !graphLoading &&
                      !graphLoadError && (
                        <p role="status">
                          This course graph has no stages yet.
                        </p>
                      )
                    ))}
                  {filters.viewMode === "graph" ? (
                    <GraphCanvas
                      key={roadmap.id}
                      graphId={roadmap.id}
                      nodes={filteredGraphData.nodes}
                      edges={filteredGraphData.edges}
                      cycleEdges={graphData.edges}
                      highlightedIds={highlightedIds}
                      layout={graphLayoutMode}
                      onLayoutModeChange={setGraphLayoutMode}
                      selectedId={selectedGraphNodeId}
                      onSelect={selectGraphNode}
                      onEdgeCreate={createGraphEdge}
                      onLayoutChange={(positions) =>
                        void persistLayout(positions)
                      }
                    />
                  ) : (
                    <GraphListView
                      nodes={filteredGraphData.nodes}
                      edges={graphData.edges}
                      orderingNodes={graphData.nodes}
                      selectedId={selectedGraphNodeId}
                      onSelect={selectGraphNode}
                    />
                  )}
                  {highlightedIds.length > 0 && (
                    <div role="status">
                      Highlighting {highlightedIds.length} stages on the
                      learning path.{" "}
                      <button onClick={() => setHighlightedIds([])}>
                        Clear path highlight
                      </button>
                    </div>
                  )}
                  {selectedNodeObj && (
                    <NodePanel
                      persistLibrary={!mock}
                      manageUrl={false}
                      scheduleScope="course"
                      onAskQuestion={!mock && roadmapApproved ? (id) => {
                        setNodePanelOpen(false);
                        setQuestionNode(id);
                      } : undefined}
                      onOpenFullStage={(id) => {
                        setNodePanelOpen(false);
                        setStageNodeId(id);
                      }}
                      onScheduleNode={
                        roadmapApproved
                          ? (id) => {
                              setNodePanelOpen(false);
                              setSchedulingNode(id);
                              setScheduleOpen(true);
                            }
                          : undefined
                      }
                      onHighlightPath={(ids) => {
                        setHighlightedIds(
                          selectedNodeObj.type === "milestone"
                            ? [
                                ...computeMilestoneScope(
                                  selectedNodeObj.id,
                                  roadmap.nodes,
                                  graphData.edges,
                                ),
                              ]
                            : ids,
                        );
                        setNodePanelOpen(false);
                        setFilters((f) => ({ ...f, viewMode: "graph" }));
                      }}
                      onOpenSyllabusPage={
                        (page) => {
                          setNodePanelOpen(false);
                          if (!draft && roadmap.course_id) {
                            void fetchSavedSyllabus(roadmap.course_id)
                              .then((saved) => {
                                setDraft(saved);
                                setSourcePage(page);
                              })
                              .catch(() => {
                                setSourcePage(page);
                              });
                          } else {
                            setSourcePage(page);
                          }
                        }
                      }
                      onOpenMaterialPage={
                        roadmap.course_id || draft?.course_id
                          ? (sourceId, page) => {
                              setNodePanelOpen(false);
                              setMaterialPage({ sourceId, page });
                            }
                          : undefined
                      }
                      roadmapId={roadmap.id}
                      node={selectedNodeObj}
                      allNodes={roadmap.nodes}
                      edges={roadmap.edges}
                      isOpen={nodePanelOpen && !hiddenSelectedNode}
                      onLocalGraph={() => {
                        setFilters((f) => ({ ...f, isLocalGraph: true }));
                        setNodePanelOpen(false);
                      }}
                      onClose={() => setNodePanelOpen(false)}
                      onSelectNode={selectGraphNode}
                      known={
                        fullGraph?.nodes.find((n) => n.id === selectedNodeObj.id)
                          ?.known ?? null
                      }
                      onToggleKnown={
                        mock
                          ? undefined
                          : (id, known) =>
                              void setNodeKnown(id, known)
                                .then(() => setGraphReload((n) => n + 1))
                                .catch((e) =>
                                  setError(
                                    errorMessage(e),
                                  ),
                                )
                      }
                    />
                  )}
                  <div className="core-edges">
                    {roadmap.edges.map((e, i) => (
                      <div
                        className="core-edge"
                        key={`${e.parent_id}-${e.child_id}-${i}`}
                      >
                        <span>
                          {title(
                            roadmap.nodes.find((n) => n.id === e.parent_id),
                          )}{" "}
                          →{" "}
                          {title(
                            roadmap.nodes.find((n) => n.id === e.child_id),
                          )}
                        </span>
                        <small>
                          {e.kind} · {e.origin} ·{" "}
                          {Math.round(e.confidence * 100)}%
                        </small>
                        <button onClick={() => removeEdge(e)}>Remove edge</button>
                      </div>
                    ))}
                  </div>
                  <div className="core-row">
                    <label>
                      Learn first
                      <select
                        aria-label="Learn first"
                        value={parent}
                        onChange={(e) => {
                          const next = e.target.value;
                          setParent(next);
                          setEdgeError(
                            next && next === child ? SELF_EDGE_ERROR : "",
                          );
                        }}
                      >
                        <option value="">Select stage</option>
                        {edgeNodeOptions}
                      </select>
                    </label>
                    <label>
                      Learn next
                      <select
                        aria-label="Learn next"
                        value={child}
                        onChange={(e) => {
                          const next = e.target.value;
                          setChild(next);
                          setEdgeError(
                            next && next === parent ? SELF_EDGE_ERROR : "",
                          );
                        }}
                      >
                        <option value="">Select stage</option>
                        {edgeNodeOptions}
                      </select>
                    </label>
                    <button
                      disabled={busy || !parent || !child || parent === child}
                      onClick={submitEdgeForm}
                    >
                      Add edge
                    </button>
                  </div>
                  {edgeError && (
                    <p role="alert" className="core-error">
                      {edgeError}
                    </p>
                  )}
                </section>
              )}
              {page === "Library" ? (
                <section className="card core-panel core-confirm-plan">
                  <p>
                    This is a proposal. You decide when to apply the roadmap.
                  </p>
                  <div className="core-actions">
                    <button onClick={() => setStage("review")}>
                      ← Back to edit syllabus
                    </button>
                    <button
                      className="primary-action"
                      disabled={
                        busy ||
                        !Number.isInteger(weekly) ||
                        weekly < 25 ||
                        weekly > 10080
                      }
                      onClick={approveRoadmap}
                    >
                      Approve roadmap
                    </button>
                  </div>
                </section>
              ) : (
                <section className="card core-panel">
                  <h3>Add to schedule</h3>
                  <p>Choose suitable study hours before creating sessions.</p>
                  <button
                    className="primary-action"
                    onClick={() => {
                      setSchedulingNode(null);
                      setScheduleOpen(true);
                    }}
                  >
                    Add to schedule
                  </button>
                </section>
              )}
            </>
          )}
          {scheduleOpen && (
            <Modal
              title="Choose study hours"
              onClose={() => setScheduleOpen(false)}
            >
              <div className="core-panel">
                {schedulingNode && (
                  <p>
                    Currently only the entire roadmap can be scheduled,
                    including stage “
                    {title(roadmap?.nodes.find((n) => n.id === schedulingNode))}
                    ”. This does not schedule this stage alone.
                  </p>
                )}
                <div className="core-row">
                  <label>
                    Weekly available minutes
                    <input
                      type="number"
                      min="25"
                      value={weekly}
                      onChange={(e) => setWeekly(Number(e.target.value))}
                    />
                  </label>
                  <label>
                    Max minutes per day
                    <input
                      type="number"
                      min="25"
                      max="1440"
                      value={daily}
                      onChange={(e) => setDaily(Number(e.target.value))}
                    />
                  </label>
                </div>
                <div className="core-actions">
                  <button onClick={() => setScheduleOpen(false)}>Cancel</button>
                  <button
                    className="primary-action"
                    disabled={
                      busy ||
                      !Number.isInteger(weekly) ||
                      weekly < 25 ||
                      weekly > 10080 ||
                      !Number.isInteger(daily) ||
                      daily < 25 ||
                      daily > 1440
                    }
                    onClick={schedule}
                  >
                    Create schedule
                  </button>
                </div>
              </div>
            </Modal>
          )}
        </>
      )}
      {/* Live mode shows the real calendar (Workspace) instead. */}
      {page === "Schedule" && plan && (
        <section className="card core-panel">
          <h2>{mock ? "S7 · Study schedule" : "New roadmap sessions"}</h2>
          {!!plan?.unscheduled?.length && (
            <p role="alert">
              {plan.unscheduled.length} stages could not be scheduled.
              Overloaded weeks:{" "}
              {plan.overloaded_weeks?.join(", ") ||
                "Increase study time or check your availability."}
            </p>
          )}
          {plan?.sessions.length ? (
            <ul className="core-sessions">
              {plan.sessions.map((s) => (
                <li key={s.id}>
                  <strong>{s.title}</strong>
                  <span>{new Date(s.starts_at).toLocaleString("en-US")}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p>Add your roadmap to the schedule to view study sessions.</p>
          )}
        </section>
      )}
    </div>
  );
}
