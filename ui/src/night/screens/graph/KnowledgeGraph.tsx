import "./preview";
import "./graph.css";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { BackendError, call, errorMessage } from "../../../api/backend";
import { fetchRoadmapGraph } from "../../../api/graph";
import type { Roadmap } from "../../../api/types";
import { createsCycle, type Prereq } from "../../../concepts";
import { latestRoadmap, useApp, type Course } from "../../data/AppData";
import { courseOfNode } from "../../data/courseOfNode";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Empty, IconButton, Legend, Seg, Skeleton, STATUS_LABEL, type StatusTone } from "../../ui/kit";
import { copyFor, statusLabel, statusLabels } from "./copy";
import { GraphSvg, paintGraph } from "./GraphSvg";
import { ListView } from "./ListView";
import { buildModel, defaultFocus, matchesQuery, paintState, pathBetween, type Filter, type GraphBlock, type KNode, type Scope } from "./model";
import { NodePanel, type PanelMsg } from "./NodePanel";
import { useCamera } from "./useCamera";

const enc = encodeURIComponent;
const TONES = Object.keys(STATUS_LABEL) as StatusTone[];
const blockLabel = (c: Course) => (c.code && !c.title.startsWith(c.code) ? `${c.code} · ${c.title}` : c.title);
const bare = (title: string) => title.replace(/[.\s]+$/, "");
const prefersReduced = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** "All courses": every course's latest roadmap graph, the course in focus first. */
async function loadAllBlocks(courses: Course[], firstId?: string): Promise<GraphBlock[]> {
  const order = [...courses].sort((a, b) => Number(b.id === firstId) - Number(a.id === firstId));
  const out = await Promise.all(
    order.map(async (c): Promise<GraphBlock | Error | null> => {
      try {
        const head = latestRoadmap(await call<Roadmap[]>(`/courses/${enc(c.id)}/roadmaps`));
        if (!head) return null;
        return { courseId: c.id, label: blockLabel(c), roadmapId: head.id, graph: await fetchRoadmapGraph(head.id) };
      } catch (e) {
        return e instanceof Error ? e : new Error(errorMessage(e));
      }
    }),
  );
  const blocks = out.filter((b): b is GraphBlock => !!b && !(b instanceof Error));
  const failed = out.find((b): b is Error => b instanceof Error);
  if (!blocks.length && failed) throw failed;
  return blocks;
}

/** Knowledge graph (#graph, #graph/<nodeId>): every concept of the course by week, with its prerequisites. */
export default function KnowledgeGraph({ arg }: { arg?: string }) {
  const app = useApp();
  const t = copyFor(app.vi);
  const course = app.course;
  useCrumb(course ? [course.code || course.title, t.crumb] : [t.crumb]);

  const [scope, setScope] = useState<Scope>("course");
  const [steps, setSteps] = useState(1);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [list, setList] = useState(false);
  const [sel, setSel] = useState<string | null>(arg ?? null);
  const [msg, setMsg] = useState<PanelMsg>(null);
  const [cycle, setCycle] = useState<[string, string][] | null>(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const reduce = useMemo(prefersReduced, []);

  // ---- data ----
  const roadmapId = app.roadmap?.id;
  const one = useAsync(roadmapId ? () => fetchRoadmapGraph(roadmapId).then((graph) => ({ roadmapId, graph })) : null, [roadmapId]);
  // useAsync keeps the last reply while the next loads: after a course switch that is the previous
  // course's graph, which must never be drawn (or edited) under the new course's roadmap id.
  const oneData = one.data && one.data.roadmapId === roadmapId ? one.data.graph : undefined;
  const coursesKey = (app.courses ?? []).map((c) => c.id).join(",");
  const all = useAsync(
    scope === "all" && app.courses?.length ? () => loadAllBlocks(app.courses ?? [], course?.id) : null,
    [scope === "all", coursesKey, course?.id],
  );
  const courseBlocks = useMemo<GraphBlock[]>(
    () => (course && roadmapId && oneData ? [{ courseId: course.id, label: blockLabel(course), roadmapId, graph: oneData }] : []),
    [course, roadmapId, oneData],
  );
  // Local graph around a node of another course (picked in All courses) keeps that course's graph.
  const [localBlock, setLocalBlock] = useState<GraphBlock | null>(null);
  // Read when an edit finishes: Local graph may have been entered while it ran.
  const localRef = useRef(localBlock);
  localRef.current = localBlock;
  useEffect(() => {
    if (scope !== "local") setLocalBlock(null);
  }, [scope]);
  const blocks =
    scope === "all" && all.data?.length ? all.data : scope === "local" && localBlock && localBlock.courseId !== course?.id ? [localBlock] : courseBlocks;
  const model = useMemo(() => buildModel(blocks, t.unscheduled), [blocks, t.unscheduled]);
  const blocksKey = blocks.map((b) => b.roadmapId).join(",");
  const view = useMemo(() => ({ sel, q, filter, scope, k: steps }), [sel, q, filter, scope, steps]);
  const paint = useMemo(() => paintState(model, view), [model, view]);

  // ---- refs for stable callbacks ----
  const svgRef = useRef<SVGSVGElement | null>(null);
  const vpRef = useRef<SVGGElement | null>(null);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLElement | null>(null);
  const pinRef = useRef<HTMLDivElement | null>(null);
  const listBtnRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const lastClosedId = useRef<string | null>(null);
  const live = useRef({ sel, list, scope, model });
  live.current = { sel, list, scope, model };
  const pending = useRef<{ id: string; focus: boolean; was: boolean } | null>(null);

  // The svg is on screen only once the states below (loading, no course, no roadmap, error) are
  // past. `ready` must follow that: the svg element is replaced after a skeleton, and the camera
  // re-attaches its wheel/drag listeners only when `ready` turns true again.
  const loadingGraph = app.courses === null || (!!course && app.roadmap === undefined) || (!!roadmapId && !oneData && (one.loading || !one.error));
  const showing = !!course && !!roadmapId && !loadingGraph && !(one.error && !oneData);
  const ready = showing && !list && model.nodes.length > 0;
  const panelWidth = useCallback(
    () => (live.current.sel && typeof window !== "undefined" && window.innerWidth > 900 ? panelRef.current?.offsetWidth || 380 : 0),
    [],
  );
  const cam = useCamera({ svg: svgRef, vp: vpRef, canvas: canvasRef, panelWidth, reduce, ready });

  const select = useCallback((id: string | null, focus = false) => {
    const was = live.current.sel;
    if (!was && id) {
      const active = document.activeElement as HTMLElement | null;
      openerRef.current = active && !panelRef.current?.contains(active) ? active : null;
    } else if (was && !id) {
      lastClosedId.current = was;
    }
    setSel(id);
    setMsg(null);
    setCycle(null);
    setTick((n) => n + 1);
    try {
      history.replaceState(history.state, "", href("graph", id ?? undefined));
    } catch {
      /* sandboxed: the URL just does not follow */
    }
    if (live.current.list) {
      if (id) {
        setList(false);
        pending.current = { id, focus: true, was: false };
      }
      return;
    }
    if (!id && live.current.scope === "local") setScope("course");
    if (id) pending.current = { id, focus, was: !!was };
  }, []);
  const pick = useCallback((id: string) => select(id), [select]);
  const vi = app.vi;
  const statusText = useCallback((id: string) => {
    const n = live.current.model.byId.get(id);
    return n ? statusLabel(n.tone, vi, STATUS_LABEL) : "";
  }, [vi]);

  // A selection that is not in the graph any more (other scope, stale link) is dropped. The node
  // in the address may belong to another course: that course is looked up and selected first.
  const { setCourseId } = app;
  const lost = Boolean(sel && !loadingGraph && !(one.error && !oneData) && !all.loading && !model.byId.has(sel));
  const named = lost && sel === arg ? arg : undefined;
  const owner = useAsync(named ? () => courseOfNode(named, (app.courses ?? []).map((c) => c.id)) : null, [named]);
  const shownCourse = app.roadmap?.course_id;
  useEffect(() => {
    if (!lost || (named && owner.data === undefined && !owner.error)) return;
    if (named && owner.data && owner.data !== shownCourse) setCourseId(owner.data);
    else setSel(null);
  }, [lost, named, owner.data, owner.error, shownCourse, setCourseId]);

  // Selection, search, filter and scope: classes in place, never a new svg.
  useLayoutEffect(() => {
    if (ready) paintGraph(vpRef.current, sel, paint.dim, paint.nb);
  }, [ready, model, cycle, sel, paint]);

  // Camera: restore after the svg mounts, glide into the fit the first time and when the graphs change.
  const fitted = useRef("");
  useLayoutEffect(() => {
    if (!ready) return;
    cam.apply();
    if (fitted.current === blocksKey) return;
    const first = !fitted.current;
    fitted.current = blocksKey;
    const pos = live.current.model.pos;
    const go = () => {
      const s = live.current.sel;
      if (!first) return cam.fit(pos);
      if (s && pos[s]) {
        cam.t.current = cam.fitT(pos);
        cam.apply();
        cam.centerOn(pos[s]);
      } else cam.intro(pos);
    };
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(go);
    else go();
  }, [ready, blocksKey, cam]);

  // Glide to a node the panel would cover (or that was asked for).
  useEffect(() => {
    const p = pending.current;
    if (!p || !ready) return;
    pending.current = null;
    const pt = live.current.model.pos[p.id];
    if (!p.focus && cam.inView(pt)) return;
    const h = window.setTimeout(() => cam.centerOn(pt), p.was ? 0 : 60);
    return () => window.clearTimeout(h);
  }, [tick, ready, cam]);

  // Panel content crossfades when it switches from one node to another.
  const prevSel = useRef(sel);
  useLayoutEffect(() => {
    const was = prevSel.current;
    prevSel.current = sel;
    if (!sel || !was || was === sel) return;
    if (panelRef.current) panelRef.current.scrollTop = 0;
    const pin = pinRef.current;
    if (!reduce && pin && typeof pin.animate === "function")
      pin.animate([{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }], { duration: 320, easing: "cubic-bezier(.22,.8,.24,1)" });
  }, [sel, reduce]);

  // Keep the last node in the panel while it slides away.
  const lastShown = useRef<KNode | null>(null);
  const selNode = sel ? model.byId.get(sel) ?? null : null;
  if (selNode) lastShown.current = selNode;
  const shown = selNode ?? lastShown.current;
  const open = !!selNode;

  // Move focus into the panel when it opens (essential when List view unmounts the opener),
  // and return focus to the opener, the closed SVG node, or the List view button when it closes.
  const wasOpen = useRef(false);
  useEffect(() => {
    const prev = wasOpen.current;
    wasOpen.current = open;
    if (open && !prev) {
      panelRef.current?.focus({ preventScroll: true });
    } else if (!open && prev) {
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener && opener.isConnected && opener !== document.body) {
        opener.focus({ preventScroll: true });
        return;
      }
      const closedId = lastClosedId.current;
      const nodeEl = closedId
        ? [...(svgRef.current?.querySelectorAll<SVGGElement>(".g-node") ?? [])].find((el) => el.dataset.id === closedId)
        : undefined;
      if (nodeEl) nodeEl.focus({ preventScroll: true });
      else listBtnRef.current?.focus({ preventScroll: true });
    }
  }, [open]);

  // Allow Escape to close the details panel from anywhere on the screen.
  useEffect(() => {
    if (!open) return;
    const onWindowKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      select(null);
    };
    window.addEventListener("keydown", onWindowKey);
    return () => window.removeEventListener("keydown", onWindowKey);
  }, [open, select]);

  // ---- toolbar ----
  const changeScope = (s: Scope) => {
    if (s === scope) return;
    setScope(s);
    if (s === "local") {
      if (!sel) {
        const f = defaultFocus(model);
        if (f) select(f, true);
      } else {
        const n = model.byId.get(sel);
        setLocalBlock(n && n.courseId !== course?.id ? blocks.find((b) => b.roadmapId === n.roadmapId) ?? null : null);
        pending.current = { id: sel, focus: true, was: true };
        setTick((n) => n + 1);
      }
    }
  };

  // ---- prerequisite edits ----
  // Each re-read of a retained graph gets a number: an older reply (a Retry overtaken by a later
  // edit's refresh) is dropped instead of bringing back a removed edge.
  const localReads = useRef(0);
  type ReadResult = "ok" | "failed" | "stale";
  const latestRead = useRef<Promise<ReadResult>>(Promise.resolve("ok"));
  /** Re-read another course's retained graph: "ok", "failed", or "stale" when a newer read took over. */
  const refreshLocal = (roadmapId: string): Promise<ReadResult> => {
    const n = ++localReads.current;
    const read = (async (): Promise<ReadResult> => {
      try {
        const graph = await fetchRoadmapGraph(roadmapId);
        if (n !== localReads.current) return "stale";
        setLocalBlock((b) => (b && b.roadmapId === roadmapId ? { ...b, graph } : b));
        return "ok";
      } catch {
        return n !== localReads.current ? "stale" : "failed";
      }
    })();
    latestRead.current = read;
    return read;
  };
  /** The outcome of the newest read: a read overtaken by another (a Retry) follows that one, so
   *  an edit is reported as refreshed only when the graph on screen really is fresh. */
  const settledRead = async (first: Promise<ReadResult>): Promise<"ok" | "failed"> => {
    let r = await first;
    while (r === "stale") r = await latestRead.current;
    return r;
  };
  /** After a committed edit. False when the retained graph could not be re-read (the edit stands). */
  const refresh = async () => {
    await app.reloadRoadmap();
    one.reload();
    if (live.current.scope === "all") all.reload();
    const lb = live.current.scope === "local" ? localRef.current : null;
    return lb ? (await settledRead(refreshLocal(lb.roadmapId))) === "ok" : true;
  };
  /** The edit is saved but the retained graph is stale: say so and offer a re-read, not a repeat. */
  const staleMessage = (roadmapId: string, childId: string): PanelMsg => {
    const mine: PanelMsg = {
    bad: true,
    text: (
      <>
        {app.vi ? "Đã lưu, nhưng không tải lại được đồ thị." : "Saved, but the graph could not be refreshed."}{" "}
        <button
          type="button"
          className="btn sm"
          onClick={async () => {
            // Only this Retry's own success clears the message; a newer read owns any newer feedback.
            if ((await refreshLocal(roadmapId)) === "ok" && stillOn(childId)) setMsg((m) => (m === mine ? null : m));
          }}
        >
          {t.retry}
        </button>
      </>
    ),
    };
    return mine;
  };
  // Feedback belongs to the node that was edited: once another node is open, keep the edit but drop its message.
  const stillOn = (id: string) => live.current.sel === id;
  const loopMessage = (parent: KNode, child: KNode) => (
    <>
      <b>{t.loopBlocked}</b> {t.loopBody(bare(child.title), bare(parent.title))}
    </>
  );
  const addPrereq = async (parentId: string): Promise<boolean> => {
    const child = sel ? model.byId.get(sel) : undefined;
    const parent = model.byId.get(parentId);
    if (!child || !parent) return false;
    const edges = model.edges.filter((e) => e.roadmapId === child.roadmapId && e.kind !== "covers");
    const prereqs: Prereq[] = edges.map((e) => ({ parent_id: e.a, child_id: e.b, kind: "strict", confidence: 1 }));
    const refuse = (path?: [string, string][] | null) => {
      setCycle([...(path ?? pathBetween(child.id, parent.id, edges) ?? []), [parent.id, child.id]]);
      setMsg({ bad: true, text: loopMessage(parent, child) });
      return false;
    };
    if (createsCycle(prereqs, parent.id, child.id)) return refuse();
    setBusy(true);
    setCycle(null);
    try {
      await call(`/roadmaps/${enc(child.roadmapId)}/graph/edges`, {
        method: "POST",
        body: JSON.stringify({ parent_id: parent.id, child_id: child.id, kind: "strict" }),
      });
      const fresh = await refresh();
      if (stillOn(child.id))
        setMsg(fresh ? { bad: false, text: t.prereqAdded(bare(parent.title)) } : staleMessage(localRef.current?.roadmapId ?? child.roadmapId, child.id));
      return true;
    } catch (e) {
      if (!stillOn(child.id)) return false;
      if (e instanceof BackendError && (e.status === 409 || e.detail?.code === "cycle")) {
        const p = e.detail?.path;
        return refuse(p && p.length > 1 ? (p.slice(1).map((id, i) => [p[i], id]) as [string, string][]) : null);
      }
      setMsg({ bad: true, text: errorMessage(e, t.addPrereqFailed) });
      return false;
    } finally {
      setBusy(false);
    }
  };
  const removePrereq = async (parentId: string) => {
    const child = sel ? model.byId.get(sel) : undefined;
    const parent = model.byId.get(parentId);
    if (!child || !parent) return;
    setBusy(true);
    setCycle(null);
    try {
      await call(`/roadmaps/${enc(child.roadmapId)}/graph/edges/${enc(parent.id)}/${enc(child.id)}`, { method: "DELETE" });
      const fresh = await refresh();
      if (stillOn(child.id))
        setMsg(fresh ? { bad: false, text: t.prereqRemoved(bare(parent.title)) } : staleMessage(localRef.current?.roadmapId ?? child.roadmapId, child.id));
    } catch (e) {
      if (stillOn(child.id)) setMsg({ bad: true, text: errorMessage(e, t.removePrereqFailed) });
    } finally {
      setBusy(false);
    }
  };

  // ---- states before there is a graph ----
  if (loadingGraph)
    return (
      <div className="kg-state" aria-busy="true">
        <Skeleton height={44} />
        <Skeleton height={420} />
      </div>
    );
  if (!course)
    return (
      <div className="kg-state">
        <Empty title={t.noCourse} action={<Button variant="primary" href="#upload">{t.addCourse}</Button>}>
          {t.noCourseBody}
        </Empty>
      </div>
    );
  if (!roadmapId)
    return (
      <div className="kg-state">
        <Empty title={t.noRoadmap} action={<Button href="#roadmap">{t.back}</Button>}>
          {t.noRoadmapBody(course.code || course.title)}
        </Empty>
      </div>
    );
  if (one.error && !oneData)
    return (
      <div className="kg-state">
        <Alert tone="red" action={<Button sm onClick={one.reload}>{t.retry}</Button>}>
          {t.loadFailed(one.error)}
        </Alert>
      </div>
    );

  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape" && sel) {
      e.stopPropagation();
      select(null);
    }
  };

  return (
    <div className={`kg${open ? " has-sel" : ""}`} onKeyDown={onKey}>
      <div className="kg-canvas" ref={canvasRef}>
        <div className="kg-tools">
          <a className="btn sm" href="#roadmap">
            ← {t.back}
          </a>
          <input
            className="search"
            type="search"
            placeholder={t.search}
            aria-label={t.searchLabel}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && q.trim()) {
                const first =
                  model.nodes.find((n) => !paint.dim.has(n.id)) ??
                  model.nodes.find((n) => (filter === "all" || n.tone === filter) && matchesQuery(n, q));
                if (first) {
                  e.preventDefault();
                  select(first.id, true);
                }
              }
            }}
          />
          <Seg<Scope>
            label={t.scope}
            value={scope}
            onChange={changeScope}
            options={[
              ["course", t.course],
              ["all", t.all],
              ["local", t.local],
            ]}
          />
          {scope === "local" && (
            <div className="kg-steps on">
              <Seg<string>
                label={t.stepsLabel}
                value={String(steps)}
                onChange={(v) => setSteps(Number(v))}
                options={[1, 2, 3].map((n) => [String(n), t.steps(n)] as const)}
              />
            </div>
          )}
          <select className="kg-filter" value={filter} onChange={(e) => setFilter(e.target.value as Filter)} aria-label={t.filter}>
            <option value="all">{t.allStatuses}</option>
            {TONES.map((s) => (
              <option key={s} value={s}>
                {statusLabel(s, app.vi, STATUS_LABEL)}
              </option>
            ))}
          </select>
          <button ref={listBtnRef} type="button" className="btn sm" aria-pressed={list} onClick={() => setList((v) => !v)}>
            {list ? t.graphView : t.listView}
          </button>
          {scope === "all" && all.loading && <span className="chip">{t.allLoading}</span>}
          {scope === "all" && all.error && (
            <Button sm onClick={all.reload}>
              {t.allFailed}
            </Button>
          )}
        </div>

        {model.nodes.length === 0 ? (
          <div className="kg-state">
            <Empty title={t.empty}>{t.emptyBody}</Empty>
          </div>
        ) : list ? (
          <ListView model={model} visible={(n) => !paint.dim.has(n.id)} sel={sel} vi={app.vi} t={t} onOpen={(id) => select(id, true)} />
        ) : (
          <GraphSvg
            model={model}
            cycle={cycle}
            svgRef={svgRef}
            vpRef={vpRef}
            onPick={pick}
            statusText={statusText}
            reduce={reduce}
            label={t.svgLabel}
          />
        )}

        {!list && model.nodes.length > 0 && (
          <div className="kg-zoom">
            <IconButton label={t.zoomIn} onClick={() => cam.zoomBy(1.25)}>
              +
            </IconButton>
            <IconButton label={t.zoomOut} onClick={() => cam.zoomBy(0.8)}>
              −
            </IconButton>
            <IconButton label={t.fit} onClick={() => cam.fit(model.pos)}>
              ⤢
            </IconButton>
          </div>
        )}
        <div className="card tight kg-legend">
          <Legend labels={statusLabels(app.vi)} />
          <div className="faint mono" style={{ fontSize: 10.5, marginTop: 8 }}>
            {t.hint}
          </div>
        </div>
      </div>
      <aside className="kg-panel" ref={panelRef} tabIndex={-1} aria-hidden={!open} inert={!open} aria-label={shown?.title ?? t.crumb}>
        <div className="kg-pin" ref={pinRef}>
          {shown && (
            <NodePanel
              key={shown.id}
              node={shown}
              model={model}
              vi={app.vi}
              t={t}
              msg={msg}
              busy={busy}
              onOpen={(id) => {
                select(id, true);
                // The link that was clicked goes away with the old node's panel: keep focus in the
                // panel (Esc still closes it, Tab continues from the top).
                panelRef.current?.focus({ preventScroll: true });
              }}
              onClose={() => select(null)}
              onStage={(n) => {
                // Stage looks the node up in the selected course's roadmap: select its course first.
                if (n.courseId !== course?.id) app.setCourseId(n.courseId);
              }}
              onAdd={addPrereq}
              onRemove={(id) => void removePrereq(id)}
            />
          )}
        </div>
      </aside>
    </div>
  );
}
