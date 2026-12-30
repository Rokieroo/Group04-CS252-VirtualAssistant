import { useRef, useState } from "react";
import { errorMessage } from "../../../api/backend";
import { pageRanges } from "../../../api/materials";
import { editLibrary } from "../../../api/personalLibrary";
import { sendResourceFeedback } from "../../../api/resources";
import { Alert, Button, Empty, Skeleton, useToast } from "../../ui/kit";
import { fetchRecommendations, isHttp, matchRecommendation, recordOpen, sendRecommendationEvent, sendSourceFeedback } from "./api";
import { useLabels } from "./labels";
import type { SourceRef } from "./SourcePage";
import type { SourceItem, StageSources } from "./useStageSources";

const FILTERS = ["All", "Video", "Article", "Interactive", "My files"] as const;
type Filter = (typeof FILTERS)[number];

function Ring({ n }: { n: number }) {
  const R = 17;
  const L = 2 * Math.PI * R;
  const c = n >= 85 ? "var(--teal)" : n >= 75 ? "var(--lav)" : "var(--amber)";
  return (
    <span className="score sm" aria-label={`Match score ${n}`}>
      <svg viewBox="0 0 40 40" aria-hidden="true">
        <circle cx="20" cy="20" r={R} stroke="var(--line)" />
        <circle cx="20" cy="20" r={R} stroke={c} strokeDasharray={`${(L * n) / 100} ${L}`} strokeLinecap="round" />
      </svg>
      <span aria-hidden="true">{n}</span>
    </span>
  );
}

/**
 * Sources tab: the learner's files, then verified sources, then unverified suggestions. Each row
 * opens to its excerpt, why it was picked, and Open / Pin / Report. Thumbs send real feedback;
 * a thumbs-down or report swaps in the next best source.
 */
export function Sources({ nodeId, data, onOpenSource, onAddFiles }: { nodeId: string; data: StageSources; onOpenSource: (s: SourceRef) => void; onAddFiles: () => void }) {
  const L = useLabels();
  const toast = useToast();
  const [filter, setFilter] = useState<Filter>("All");
  const [thumbs, setThumbs] = useState<Record<string, "up" | "down">>({});
  const [leaving, setLeaving] = useState<Set<string>>(new Set());
  const [replaced, setReplaced] = useState(false);
  const [busy, setBusy] = useState(false);
  const sending = useRef(new Set<string>());

  const searchAgain = async () => {
    setBusy(true);
    try {
      await data.searchAgain();
    } catch (e) {
      toast(errorMessage(e, "Could not start a new search."));
    } finally {
      setBusy(false);
    }
  };

  const feedback = async (item: SourceItem, helpful: boolean, report = false) => {
    // One answer per source: a second tap while the first is in flight (or after a thumbs-down)
    // would record it twice and swap in two replacements.
    if (sending.current.has(item.key) || leaving.has(item.key)) return;
    sending.current.add(item.key);
    try {
      const { replacement } = report
        ? await reportSource(item)
        : item.key.startsWith("r:")
          ? await sendResourceFeedback(item.id, { node_id: nodeId, helpful })
          : await rankedFeedback(item, helpful);
      if (helpful) {
        setThumbs((t) => ({ ...t, [item.key]: "up" }));
        toast(L.thanks);
        return;
      }
      setThumbs((t) => ({ ...t, [item.key]: "down" }));
      setLeaving((s) => new Set(s).add(item.key));
      window.setTimeout(() => data.replace(item.key, replacement), 250);
      if (replacement) setReplaced(true);
      toast(report ? L.reported : replacement ? L.replaced : L.thanks);
    } catch (e) {
      toast(errorMessage(e, L.feedbackFailed));
    } finally {
      sending.current.delete(item.key);
    }
  };

  /** Reports go to POST /roadmap-nodes/{node_id}/sources:feedback so the reason is stored and the source hidden. */
  const reportSource = async (item: SourceItem): Promise<{ replacement: null }> => {
    const res = await sendSourceFeedback(nodeId, {
      source_key: item.sourceKey,
      helpful: false,
      reason: "report",
    });
    if (!res.hidden) await editLibrary(nodeId, item.sourceKey, { state: "hidden" }).catch(() => undefined);
    return { replacement: null };
  };

  /**
   * Ranked sources (GET /concepts/{id}/sources) are not NodeResource rows, so POST
   * /resources/{id}/feedback 404s for them. Their answer goes to the node's recommendation row
   * (#410), and a thumbs-down also hides the source on this stage so it is not offered again.
   */
  const rankedFeedback = async (item: SourceItem, helpful: boolean): Promise<{ replacement: null }> => {
    const rec = matchRecommendation(await fetchRecommendations(nodeId).catch(() => []), item);
    if (rec) await sendRecommendationEvent(rec.id, helpful ? "helpful" : "not_helpful");
    if (!helpful) await editLibrary(nodeId, item.sourceKey, { state: "hidden" });
    else if (!rec) throw new Error(L.feedbackUnavailable);
    return { replacement: null };
  };

  const pin = async (item: SourceItem) => {
    try {
      await editLibrary(nodeId, item.sourceKey, { state: item.pinned ? "none" : "pinned" });
      data.setPinned(item.key, !item.pinned);
    } catch (e) {
      toast(errorMessage(e, "Could not pin this source."));
    }
  };

  if (data.loading)
    return (
      <div className="stack" aria-busy="true">
        <Skeleton height={64} />
        <Skeleton height={64} />
        <Skeleton height={64} />
      </div>
    );
  if (data.error)
    return (
      <Alert tone="red" action={<Button sm onClick={data.reload}>{L.retry}</Button>}>
        {data.error}
      </Alert>
    );
  if (data.searching && !data.items.length)
    return (
      <div className="stack" role="status">
        <div className="alert lav">
          <span className="typing" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <div>
            <b>{L.searching}</b> {L.searchingSub}
          </div>
        </div>
        <Skeleton height={64} />
        <Skeleton height={64} />
      </div>
    );
  if (data.timedOut && !data.items.length)
    return (
      <div className="stack">
        <Alert
          action={
            <div className="row" style={{ gap: 6 }}>
              <Button sm onClick={onAddFiles}>{L.addNotes}</Button>
              <Button sm variant="primary" disabled={busy} onClick={() => void searchAgain()}>
                {L.searchAgain}
              </Button>
            </div>
          }
        >
          <b>{L.searchTimedOutTitle}</b> {L.searchTimedOutBody}
        </Alert>
      </div>
    );
  if (data.insufficient)
    return (
      <Empty
        title={L.noneTitle}
        action={
          <div className="row" style={{ justifyContent: "center" }}>
            <Button onClick={onAddFiles}>{L.addNotes}</Button>
            <Button variant="primary" disabled={busy} onClick={() => void searchAgain()}>
              {L.searchAgain}
            </Button>
          </div>
        }
      >
        {L.noneBody}
      </Empty>
    );

  const shown = data.items.filter((i) => (filter === "All" ? true : filter === "My files" ? i.group === "own" : i.fmt === filter));

  const row = (r: SourceItem) => {
    const own = r.group === "own";
    const meta = [own ? L.yourUpload : null, r.format, r.minutes ? L.min(r.minutes) : null, r.lang, r.pinned ? L.pinned : null].filter(Boolean);
    return (
      <details key={r.key} className={`src${r.pinned ? " pinned" : ""}${leaving.has(r.key) ? " st-leaving" : ""}`} data-testid="source-row">
        <summary>
          <Ring n={r.score} />
          <span className="src-main">
            <b>{r.title}</b>
            <span className="faint src-meta">
              {r.domain && <span className="domain">{r.domain}</span>}
              {r.domain && meta.length ? " · " : ""}
              {meta.join(" · ")}
              {own && r.pages.length ? ` · p.${pageRanges(r.pages)}` : ""}
            </span>
          </span>
          {!own && (
            <span className="src-act">
              <button
                type="button"
                className="icon-btn thumb"
                aria-label={L.helpful}
                title={L.helpful}
                aria-pressed={thumbs[r.key] === "up"}
                onClick={(e) => {
                  e.preventDefault();
                  if (thumbs[r.key] !== "up") void feedback(r, true);
                }}
              >
                ▲
              </button>
              <button
                type="button"
                className="icon-btn thumb down"
                aria-label={L.notHelpful}
                title={L.notHelpful}
                aria-pressed={thumbs[r.key] === "down"}
                onClick={(e) => {
                  e.preventDefault();
                  void feedback(r, false);
                }}
              >
                ▼
              </button>
            </span>
          )}
        </summary>
        <div className="src-more">
          {(r.quote || (own && r.reason)) && <p className="excerpt">“{r.quote || r.reason}”</p>}
          <div className="why">
            {!own && r.reason && <div>· {r.reason}</div>}
            {r.institution && <div>· {r.institution}</div>}
            {r.license && !own && <div>· {L.license}: {r.license}</div>}
            {r.group === "other" && <div>· {L.notVerified}</div>}
          </div>
          <div className="res-actions">
            {isHttp(r.url) ? (
              <a className="btn sm" href={r.url} target="_blank" rel="noreferrer" onClick={() => recordOpen(nodeId)} onAuxClick={() => recordOpen(nodeId)}>
                {L.open(r.domain || "source")}
              </a>
            ) : (
              r.sourceId &&
              (r.pages.length ? r.pages : [undefined]).slice(0, 3).map((p) => (
                <Button
                  key={p ?? "doc"}
                  sm
                  onClick={() => {
                    onOpenSource({ sourceId: r.sourceId, page: p ?? null, label: p ? `${r.title} · p.${p}` : r.title });
                  }}
                >
                  {p ? L.openPage(p) : r.title}
                </Button>
              ))
            )}
            <Button sm variant="ghost" onClick={() => void pin(r)}>
              {r.pinned ? L.unpin : L.pin}
            </Button>
            {!own && (
              <Button sm variant="ghost" onClick={() => void feedback(r, false, true)}>
                {L.report}
              </Button>
            )}
          </div>
        </div>
      </details>
    );
  };

  const group = (title: string, list: SourceItem[], note?: string) =>
    list.length ? (
      <section className="src-group" aria-label={title}>
        <div className="row between">
          <h2 className="kicker st-group-title">{title}</h2>
          {note && <span className="faint" style={{ fontSize: 12 }}>{note}</span>}
        </div>
        {list.map(row)}
      </section>
    ) : null;

  return (
    <div className="stack">
      {(data.takenDown || replaced) && (
        <Alert>
          <b>{data.takenDown ? L.takenDown : L.replaced}</b> {data.takenDown ? L.takenDownSub : ""}
        </Alert>
      )}
      {data.timedOut && (
        <Alert
          action={
            <Button sm disabled={busy} onClick={() => void searchAgain()}>
              {L.searchAgain}
            </Button>
          }
        >
          <b>{L.searchTimedOutTitle}</b> {L.searchTimedOutBody}
        </Alert>
      )}
      {data.searching && (
        <div className="alert lav" role="status">
          <span className="typing" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <div>{L.stillSearching}</div>
        </div>
      )}
      <div className="row between">
        <div className="row" style={{ gap: 6 }} role="group" aria-label={L.filterLabel}>
          {FILTERS.map((f) => (
            <button key={f} type="button" className="chip" aria-pressed={filter === f} onClick={() => setFilter(f)}>
              {f === "My files" ? L.tabs.files : L.filters[f]}
            </button>
          ))}
        </div>
        <Button variant="ghost" sm disabled={busy || data.searching} onClick={() => void searchAgain()}>
          ↻ {L.searchAgain}
        </Button>
      </div>
      {group(L.fromFiles, shown.filter((r) => r.group === "own"))}
      {group(L.verified, shown.filter((r) => r.group === "verified"))}
      {group(L.other, shown.filter((r) => r.group === "other"), L.notVerified)}
      {!shown.length && <div className="empty">{L.noFilter(filter === "All" ? "" : filter === "My files" ? L.tabs.files : L.filters[filter])}</div>}
    </div>
  );
}
