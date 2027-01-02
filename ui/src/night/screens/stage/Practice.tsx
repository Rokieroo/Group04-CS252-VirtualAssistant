import { useEffect, useRef, useState, type ReactNode } from "react";
import { errorMessage } from "../../../api/backend";
import { fetchExercisePointers, fetchExerciseReview, fetchNodeExercises, ratePointer, reviewExercise, type ExerciseItem, type ExercisePointer } from "../../../api/exercises";
import { decideMaterial, type MaterialFile } from "../../../api/materials";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { Alert, Button, Card, Chip, Empty, Skeleton, useToast } from "../../ui/kit";
import { AiPractice } from "./AiPractice";
import { fetchAssessmentHistory, isHttp, recordOpen, type AssessmentResult } from "./api";
import { Deck } from "./Deck";
import { exerciseCard, ExerciseRow } from "./Exercises";
import { RateButtons, type Rating } from "./FlashCard";
import { citeLabel, useLabels } from "./labels";
import type { SourceRef } from "./SourcePage";
import { StageCheck } from "./StageCheck";
import type { SourceItem } from "./useStageSources";

/** An outside page, recorded as studied when it is opened. */
function OpenLink({ nodeId, url, name }: { nodeId: string; url: string; name: string }) {
  const L = useLabels();
  return (
    <a className="btn sm ghost" href={url} target="_blank" rel="noreferrer" onClick={() => recordOpen(nodeId)} onAuxClick={() => recordOpen(nodeId)}>
      {L.open(name)}
    </a>
  );
}

/** A stage without exercises still offers something to study: its best sources (#558). */
function ReadingInstead({ nodeId, sources, onOpenSource, onShowSources }: { nodeId: string; sources: SourceItem[]; onOpenSource: (s: SourceRef) => void; onShowSources: () => void }) {
  const L = useLabels();
  return (
    <section aria-label={L.readInstead}>
      <div className="row between">
        <div className="kicker">{L.readInstead}</div>
        <Button sm variant="ghost" onClick={onShowSources}>
          {L.openSources}
        </Button>
      </div>
      {sources.map((s) => (
        <div className="pr-row" key={s.key}>
          <span style={{ flex: 1 }}>
            {s.title}
            {s.domain && <span className="faint"> · {s.domain}</span>}
          </span>
          {isHttp(s.url) ? (
            <OpenLink nodeId={nodeId} url={s.url} name={s.domain || "source"} />
          ) : (
            s.sourceId && (
              <Button sm variant="ghost" onClick={() => onOpenSource({ sourceId: s.sourceId, page: s.pages[0] ?? null, label: citeLabel({ title: s.title, page: s.pages[0] }) })}>
                {s.pages[0] ? L.openPage(s.pages[0]) : s.title}
              </Button>
            )
          )}
        </div>
      ))}
    </section>
  );
}

/** Exercises we may only link to: done on their own page, then rated here like a card (#227). */
function PointerRow({ nodeId, pointer, onRated }: { nodeId: string; pointer: ExercisePointer; onRated: (p: ExercisePointer) => void }) {
  const L = useLabels();
  const toast = useToast();
  const { vi } = useApp();
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const rate = async (rating: Rating) => {
    setBusy(true);
    try {
      onRated(await ratePointer(nodeId, pointer.id, rating));
      setOpen(false);
    } catch (e) {
      toast(errorMessage(e, L.saveFailed));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="st-pointer" data-testid="pointer-row">
      <div className="pr-row">
        <span style={{ flex: 1 }}>
          {pointer.exercises} · {pointer.section}
          <span className="faint"> · {pointer.provider}</span>
          <span className="faint" role="status" style={{ display: "block", fontSize: 12.5 }}>
            {pointer.review && L.pointerDue(new Date(pointer.review.due_at).toLocaleDateString(vi ? "vi-VN" : "en-GB", { dateStyle: "medium" }))}
          </span>
        </span>
        {isHttp(pointer.url) && <OpenLink nodeId={nodeId} url={pointer.url} name={pointer.provider} />}
      </div>
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary className="faint">{L.ratePointer}</summary>
        <RateButtons busy={busy} onRate={(rating) => void rate(rating)} />
      </details>
    </div>
  );
}

/** Practice tab: cited exercises as flashcards, then the stage check. */
export function Practice({
  nodeId,
  milestone,
  locked,
  forward,
  onResult,
  onOpenSource,
  onCount,
  onShowSources,
  onMaterialsChanged,
  materialsVersion = 0,
  initialExercises,
  startCheck,
  sources,
  files,
}: {
  nodeId: string;
  /** A milestone's exercises are test questions: listed, not flashcards. */
  milestone: boolean;
  /** The stage's sources, best first, as its Sources tab lists them. */
  sources: SourceItem[];
  /** The learner's files on this stage; the stage page loads them and reports a failure. */
  files: MaterialFile[];
  onShowSources: () => void;
  onMaterialsChanged?: () => void;
  materialsVersion?: number;
  /** Exercises already fetched by Stage.tsx to avoid a duplicate request on mount. */
  initialExercises?: { data?: Awaited<ReturnType<typeof fetchNodeExercises>>; loading: boolean; error?: string | null; reload: () => void };
  locked: boolean;
  /** Bumped by the stage header's "Test me": opens the stage check straight away. */
  startCheck?: number;
  /** The way on after a passed stage check. */
  forward: ReactNode;
  onResult: (r: AssessmentResult) => void;
  onOpenSource: (s: SourceRef) => void;
  onCount?: (n: number) => void;
}) {
  const L = useLabels();
  const toast = useToast();
  const [checking, setChecking] = useState(() => Boolean(startCheck) && !locked);
  const [extraExercises, setExtraExercises] = useState<ExerciseItem[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [decidingFile, setDecidingFile] = useState<string | null>(null);
  const [reviewTick, setReviewTick] = useState(0);
  useEffect(() => {
    if (startCheck && !locked) setChecking(true);
  }, [startCheck, locked]);
  // Bumped with each fresh list, so a late "load more" reply for the old one is dropped.
  const listRun = useRef(0);
  useEffect(() => {
    listRun.current++;
    setExtraExercises([]);
  }, [nodeId, materialsVersion, reviewTick]);
  const localEx = useAsync(
    initialExercises && reviewTick === 0 ? null : () => fetchNodeExercises(nodeId, 50),
    [nodeId, materialsVersion, reviewTick, Boolean(initialExercises)],
  );
  const ex =
    initialExercises && (reviewTick === 0 || (!localEx.data && !localEx.error))
      ? initialExercises
      : localEx;
  useEffect(() => {
    if (ex.data && !ex.loading && !ex.error) onCount?.(ex.data.total ?? ex.data.exercises.length);
  }, [ex.data, ex.loading, ex.error, onCount]);
  const review = useAsync(() => fetchExerciseReview(nodeId), [nodeId, materialsVersion, reviewTick]);
  const pointers = useAsync(() => fetchExercisePointers(nodeId), [nodeId]);
  // Past "Test me" checks (#524 R3); read again after each check ends.
  const history = useAsync(checking ? null : () => fetchAssessmentHistory(nodeId), [nodeId, checking]);
  const { vi } = useApp();

  if (checking) return <StageCheck nodeId={nodeId} forward={forward} onDone={onResult} onExit={() => setChecking(false)} onOpenSource={onOpenSource} onShowSources={onShowSources} />;

  const baseItems = ex.data?.exercises ?? [];
  const seenIds = new Set(baseItems.map((it) => it.id));
  const items = [...baseItems, ...extraExercises.filter((it) => !seenIds.has(it.id))];
  const totalExercises = ex.data?.total ?? items.length;
  const hasMore = items.length < totalExercises;
  const suggestedWithExercises = files.filter(
    (f) => f.status === "suggested" && (f.exercise_count ?? 0) > 0,
  );
  const removedQuotes = (review.data ?? []).filter((it) => it.removed);
  const reading = sources.filter((s) => s.group !== "other").slice(0, 3);

  const loadMore = async () => {
    if (loadingMore || !hasMore) return;
    const run = listRun.current;
    setLoadingMore(true);
    try {
      const next = await fetchNodeExercises(nodeId, 50, items.length);
      if (run === listRun.current) setExtraExercises((prev) => [...prev, ...next.exercises]);
    } catch (e) {
      toast(errorMessage(e, L.retry));
    } finally {
      setLoadingMore(false);
    }
  };

  const decideSuggested = async (file: MaterialFile, attached: boolean) => {
    setDecidingFile(file.file_name);
    try {
      await decideMaterial(nodeId, file, attached);
      setReviewTick((n) => n + 1);
      onMaterialsChanged?.();
    } catch (e) {
      toast(errorMessage(e, L.updateFileFailed));
    } finally {
      setDecidingFile(null);
    }
  };

  const setRemoved = async (exerciseId: string, removed: boolean) => {
    try {
      await reviewExercise(nodeId, exerciseId, removed);
      toast(removed ? L.quoteRemovedToast : L.quoteRestoredToast);
      setReviewTick((n) => n + 1);
    } catch (e) {
      toast(errorMessage(e, L.quoteUpdateFailed));
    }
  };

  const exerciseProps = { nodeId, onOpenSource, onRemoveQuote: (target: ExerciseItem) => void setRemoved(target.id, true) };

  return (
    <div className="stack">
      {suggestedWithExercises.map((f) => (
        <div key={f.file_name} data-testid="suggested-exercises-banner">
          <Alert
            action={
              <div className="row" style={{ gap: 6 }}>
                <Button
                  sm
                  variant="primary"
                  disabled={decidingFile === f.file_name}
                  onClick={() => void decideSuggested(f, true)}
                >
                  {L.attach}
                </Button>
                <Button
                  sm
                  variant="ghost"
                  disabled={decidingFile === f.file_name}
                  onClick={() => void decideSuggested(f, false)}
                >
                  {L.skip}
                </Button>
              </div>
            }
          >
            {L.suggestedExercises(f.exercise_count ?? 0, f.file_name)}
          </Alert>
        </div>
      ))}
      <Card>
        {ex.loading && !ex.data ? (
          <div className="stack" aria-busy="true">
            <Skeleton height={36} />
            <Skeleton height={36} />
          </div>
        ) : ex.error ? (
          <Alert tone="red" action={<Button sm onClick={ex.reload}>{L.retry}</Button>}>
            {ex.error}
          </Alert>
        ) : items.length ? (
          <>
            {milestone ? (
              <>
                <p className="faint" style={{ fontSize: 12.5, margin: "0 0 8px" }}>{L.milestoneNote}</p>
                {items.map((it, i) => (
                  <ExerciseRow key={it.id} n={i + 1} item={it} {...exerciseProps} />
                ))}
              </>
            ) : (
              <Deck cards={items} view={(it) => exerciseCard({ item: it, ...exerciseProps }, L)} />
            )}
            {hasMore && (
              <div className="row" style={{ marginTop: 10 }}>
                <Button sm disabled={loadingMore} data-testid="load-more-exercises" onClick={() => void loadMore()}>
                  {L.loadMoreExercises(items.length, totalExercises)}
                </Button>
              </div>
            )}
          </>
        ) : (
          <>
            <Empty title={L.noExercises}>{L.noExercisesSub}</Empty>
            {reading.length > 0 && <ReadingInstead nodeId={nodeId} sources={reading} onOpenSource={onOpenSource} onShowSources={onShowSources} />}
          </>
        )}
        {review.error && (
          <Alert tone="red" action={<Button sm onClick={review.reload}>{L.retry}</Button>}>
            {review.error}
          </Alert>
        )}
        {!review.error && removedQuotes.length > 0 && (
          <details style={{ marginTop: 12 }} data-testid="removed-quotes">
            <summary className="faint" style={{ cursor: "pointer", fontSize: 12.5 }}>
              {L.removedQuotesHeading(removedQuotes.length)}
            </summary>
            <div className="stack" style={{ gap: 6, marginTop: 8 }}>
              {removedQuotes.map((rq) => (
                <div className="pr-row" key={rq.id}>
                  <span style={{ flex: 1 }}>
                    <strong>{rq.location}</strong> {rq.prompt}
                    <span className="faint"> · {citeLabel(rq.citation)}</span>
                  </span>
                  <Button sm variant="ghost" onClick={() => void setRemoved(rq.id, false)}>
                    {L.restoreQuote}
                  </Button>
                </div>
              ))}
            </div>
          </details>
        )}
        <div className="row between" style={{ marginTop: 14 }}>
          <span className="faint" style={{ fontSize: 12.5 }}>{L.practiceLine}</span>
          <Button
            variant="primary"
            disabled={locked}
            onClick={() => {
              if (locked) return toast(L.locked);
              setChecking(true);
            }}
          >
            {L.startCheck}
          </Button>
        </div>
      </Card>
      {!locked && <AiPractice nodeId={nodeId} onOpenSource={onOpenSource} />}
      {history.error && (
        <Alert tone="red" action={<Button sm onClick={history.reload}>{L.retry}</Button>}>
          {history.error}
        </Alert>
      )}
      {!history.error && (history.data ?? []).length > 0 && (
        <Card>
          <div className="kicker">{L.pastChecks}</div>
          {history.data!.map((a) => (
            <div className="pr-row" key={a.attempt_id}>
              <span style={{ flex: 1 }}>
                {a.submitted_at ? new Date(a.submitted_at).toLocaleString(vi ? "vi-VN" : "en-GB", { dateStyle: "medium", timeStyle: "short" }) : "—"}
              </span>
              <span className="mono">{a.score_pct != null ? `${Math.round(a.score_pct)}%` : "—"}</span>
              <Chip tone={a.passed ? "teal" : "amber"}>{a.passed ? L.checkPassedTag : L.checkNotPassedTag}</Chip>
            </div>
          ))}
        </Card>
      )}
      {pointers.error && (
        <Alert tone="red" action={<Button sm onClick={pointers.reload}>{L.retry}</Button>}>
          {pointers.error}
        </Alert>
      )}
      {!pointers.error && (pointers.data ?? []).length > 0 && (
        <Card>
          <div className="kicker">{L.pointers}</div>
          {(pointers.data ?? []).map((p) => (
            <PointerRow key={p.id} nodeId={nodeId} pointer={p} onRated={(rated) => pointers.setData((all) => all?.map((x) => (x.id === rated.id ? rated : x)))} />
          ))}
        </Card>
      )}
    </div>
  );
}
