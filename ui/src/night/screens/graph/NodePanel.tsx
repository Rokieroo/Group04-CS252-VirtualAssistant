import { useState, type MouseEvent, type ReactNode } from "react";
import { nodeSources, pageRanges } from "../../../api/materials";
import { safeUrl } from "../../../api/personalLibrary";
import { fetchNodeResources } from "../../../api/resources";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { Alert, Bar, Button, Cite, IconButton, Skeleton, Status, STATUS_LABEL } from "../../ui/kit";
import { statusLabel, type Copy } from "./copy";
import type { KNode, Model } from "./model";

export type PanelMsg = { bad: boolean; text: ReactNode } | null;

type SourceLine = { key: string; title: string; where: string; url?: string | null };

/** Catalog resources first; else the node's ranked sources (own uploads labelled as such). */
async function loadSources(id: string): Promise<SourceLine[]> {
  const [res, src] = await Promise.allSettled([fetchNodeResources(id), nodeSources(id)]);
  const out: SourceLine[] = [];
  if (res.status === "fulfilled")
    for (const r of res.value.resources ?? []) out.push({ key: "r" + r.id, title: r.title, where: r.domain, url: r.url });
  if (!out.length && src.status === "fulfilled")
    for (const s of src.value.sources ?? [])
      if (s.personal_state !== "hidden")
        out.push({ key: "s" + s.id, title: s.title, where: s.kind === "user_material" ? "your upload" : s.provider || s.institution || "catalog", url: s.url });
  if (!out.length && res.status === "rejected" && src.status === "rejected") throw res.reason;
  return out.slice(0, 3);
}

/** Side panel content for one concept or milestone. */
export function NodePanel({
  node,
  model,
  vi,
  t,
  msg,
  busy,
  onOpen,
  onClose,
  onAdd,
  onRemove,
  onStage,
}: {
  node: KNode;
  model: Model;
  vi: boolean;
  t: Copy;
  msg: PanelMsg;
  busy: boolean;
  onOpen: (id: string) => void;
  onClose: () => void;
  onAdd: (parentId: string) => Promise<boolean>;
  onRemove: (parentId: string) => void;
  /** Runs as the stage link is followed (before the route changes). */
  onStage?: (node: KNode) => void;
}) {
  const sources = useAsync(node.milestone ? null : () => loadSources(node.id), [node.id, node.milestone]);
  const [pick, setPick] = useState("");
  const parents = model.drawn.filter((e) => e.b === node.id).map((e) => model.byId.get(e.a)).filter((n): n is KNode => !!n);
  const children = model.drawn.filter((e) => e.a === node.id).map((e) => model.byId.get(e.b)).filter((n): n is KNode => !!n);
  const covered = model.edges.filter((e) => e.kind === "covers" && e.b === node.id).map((e) => model.byId.get(e.a)).filter((n): n is KNode => !!n);
  const parentIds = new Set(parents.map((p) => p.id));
  const candidates = model.nodes.filter((n) => n.roadmapId === node.roadmapId && !n.milestone && n.id !== node.id && !parentIds.has(n.id));
  const open = (id: string) => (e: MouseEvent) => {
    e.preventDefault();
    onOpen(id);
  };
  const link = (n: KNode) => (
    <a href={href("graph", n.id)} onClick={open(n.id)}>
      <i className={`dot st-${n.tone}`} style={{ background: "var(--c)" }} aria-hidden="true" />
      {n.title}
    </a>
  );
  const cite = node.pages.length ? `Syllabus p.${pageRanges(node.pages)}` : "Syllabus";
  const due = node.dueAt ? new Date(node.dueAt) : null;

  return (
    <>
      <div className="row between">
        <Status tone={node.tone} label={statusLabel(node.tone, vi, STATUS_LABEL)} />
        <IconButton label={t.close} onClick={onClose}>
          ✕
        </IconButton>
      </div>
      <div>
        <div className="kicker">
          {t.week(node.week)}
          {node.milestone ? ` · ${t.milestone}` : ""}
          {model.blockLabels.length ? ` · ${node.courseLabel}` : ""}
        </div>
        <h2 style={{ fontSize: 24, marginTop: 6 }}>{node.title}</h2>
      </div>
      <p className="muted" style={{ margin: 0 }}>
        {node.summary ||
          (node.milestone
            ? `${due && !Number.isNaN(due.getTime()) ? `Due ${due.toLocaleDateString(undefined, { month: "short", day: "numeric" })}. ` : ""}${node.week != null ? `Placed at week ${node.week} from your syllabus.` : "Not scheduled yet: the syllabus gives no week or term start for it."}`
            : `${node.week != null ? `Week ${node.week} of ` : "Unscheduled in "}${node.courseLabel}${node.estMinutes ? `, about ${node.estMinutes} min of study` : ""}.`)}{" "}
        <Cite>{cite}</Cite>
      </p>
      {!node.milestone && (
        <div>
          <div className="kicker" style={{ marginBottom: 8 }}>
            {t.mastery}
          </div>
          <div className="mastery">
            <Bar value={node.mastery} />
            <span className="mono" style={{ fontSize: 12 }}>
              {Math.round(node.mastery * 100)}%
            </span>
          </div>
        </div>
      )}
      {node.milestone ? (
        <div className="rel">
          <div className="kicker" style={{ marginBottom: 4 }}>
            {t.covers}
          </div>
          {covered.length ? covered.map((n) => <div key={n.id}>{link(n)}</div>) : <span className="faint" style={{ fontSize: 13 }}>{t.nothingNext}</span>}
        </div>
      ) : (
        <>
          <div className="rel">
            <div className="kicker" style={{ marginBottom: 4 }}>
              {t.learnFirst}
            </div>
            {parents.length ? (
              parents.map((p) => (
                <div className="rel-row" key={p.id}>
                  {link(p)}
                  <button type="button" className="btn ghost sm" disabled={busy} onClick={() => onRemove(p.id)} aria-label={`${t.remove} prerequisite ${p.title}`}>
                    {t.remove}
                  </button>
                </div>
              ))
            ) : (
              <span className="faint" style={{ fontSize: 13 }}>
                {t.nothingFirst}
              </span>
            )}
          </div>
          <div className="rel">
            <div className="kicker" style={{ marginBottom: 4 }}>
              {t.learnNext}
            </div>
            {children.length ? children.map((c) => <div key={c.id}>{link(c)}</div>) : <span className="faint" style={{ fontSize: 13 }}>{t.nothingNext}</span>}
          </div>
          <div>
            <div className="kicker" style={{ marginBottom: 8 }}>
              {t.sources}
            </div>
            {sources.loading && !sources.data ? (
              <Skeleton height={56} />
            ) : sources.error ? (
              <Alert tone="red" action={<Button sm onClick={sources.reload}>Retry</Button>}>
                {sources.error}
              </Alert>
            ) : sources.data?.length ? (
              <div className="stack" style={{ gap: 6, fontSize: 13 }}>
                {sources.data.map((s) => {
                  const link = safeUrl(s.url);
                  return (
                  <div className="src-line" key={s.key}>
                    {link ? (
                      <a href={link} target="_blank" rel="noopener noreferrer" style={{ color: "inherit", textDecoration: "none" }}>
                        {s.title}
                      </a>
                    ) : (
                      <span>{s.title}</span>
                    )}
                    <span className="domain">{s.where}</span>
                  </div>
                  );
                })}
              </div>
            ) : node.insufficient ? (
              <div className="alert">
                <span aria-hidden="true">!</span>
                <div>
                  <b>No verified source yet.</b> We’re still checking candidates for this concept. Upload your own notes to study it now.
                </div>
              </div>
            ) : (
              <span className="faint" style={{ fontSize: 13 }}>
                Sources are still being checked.
              </span>
            )}
          </div>
          <div>
            <div className="kicker" style={{ marginBottom: 8 }}>
              {t.editPrereqs}
            </div>
            <form
              className="row"
              style={{ flexWrap: "nowrap" }}
              onSubmit={(e) => {
                e.preventDefault();
                if (pick) void onAdd(pick).then((ok) => ok && setPick(""));
              }}
            >
              <select value={pick} onChange={(e) => setPick(e.target.value)} style={{ minWidth: 0 }} aria-label={t.addPlaceholder}>
                <option value="">{t.addPlaceholder}</option>
                {candidates.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
              </select>
              <button type="submit" className="btn sm" disabled={!pick || busy}>
                {t.add}
              </button>
            </form>
            {msg && (
              <div style={{ marginTop: 10 }}>
                <Alert tone={msg.bad ? "red" : "teal"} icon={msg.bad ? "⟲" : "✓"}>
                  {msg.text}
                </Alert>
              </div>
            )}
          </div>
        </>
      )}
      {!node.milestone &&
        (node.tone !== "locked" ? (
          <a className="btn primary" href={href("stage", node.id)} onClick={() => onStage?.(node)}>
            {t.openStage}
          </a>
        ) : (
          <button type="button" className="btn" disabled>
            {t.locked}
          </button>
        ))}
    </>
  );
}
