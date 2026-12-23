import "./stage.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { BackendError, call, errorMessage } from "../../../api/backend";
import { fetchDueReviews, submitReview, type DueReviewCard } from "../../../api/reviews";
import type { Roadmap } from "../../../api/types";
import { latestRoadmap, useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Empty, Skeleton, useToast } from "../../ui/kit";
import { fetchCourseSources, type CourseSource } from "./api";
import { Choices } from "./Exercises";
import { FlashCard, useOffline, type Rating } from "./FlashCard";
import { useLabels } from "./labels";
import { SourcePage, type SourceRef } from "./SourcePage";

/**
 * What a review card needs from the course that owns it: stage titles and source pages.
 * `titles` spans every roadmap of the course (older roadmaps keep their nodes and review cards);
 * `linkable` holds only the latest roadmap's nodes, the one the stage route opens.
 */
type CourseIndex = {
  courseId?: string;
  titles: Map<string, string>;
  linkable: Set<string>;
  pages: CourseSource[];
  /** The course's roadmaps could not be read: its titles are missing, so offer a retry. */
  failed?: boolean;
};

const titlesOf = (roadmaps: (Roadmap | null | undefined)[]) => new Map(roadmaps.flatMap((r) => r?.nodes ?? []).map((n) => [n.id, n.title] as [string, string]));
/** The roadmap AppData loads for a course: its newest. */

/**
 * Each course settles on its own: a failed roadmap lookup marks the index `failed` (the screen
 * says so and retries) but keeps the pages that did load, and never discards another course's
 * index. Missing pages only drop a citation label.
 */
async function indexCourse(courseId: string): Promise<CourseIndex> {
  const [roadmaps, pages] = await Promise.all([
    call<Roadmap[]>(`/courses/${encodeURIComponent(courseId)}/roadmaps`).catch(() => null),
    fetchCourseSources(courseId).catch(() => [] as CourseSource[]),
  ]);
  if (!roadmaps) return { courseId, titles: new Map(), linkable: new Set(), pages, failed: true };
  return { courseId, titles: titlesOf(roadmaps), linkable: new Set(latestRoadmap(roadmaps)?.nodes.map((n) => n.id) ?? []), pages };
}

const owns = (ix: CourseIndex, card: DueReviewCard) =>
  Boolean((card.node_id && ix.titles.has(card.node_id)) || (card.source_id && ix.pages.some((p) => p.id === card.source_id)));

/** Review session (#review): FSRS cards due today. Space shows the answer, 1–4 rates it. */
export default function Review() {
  const L = useLabels();
  const toast = useToast();
  const { course, courses, roadmap, setCourseId } = useApp();
  const due = useAsync<DueReviewCard[]>(() => fetchDueReviews(), []);
  const pages = useAsync(course ? () => fetchCourseSources(course.id).catch(() => []) : null, [course?.id]);
  const [index, setIndex] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [done, setDone] = useState(0);
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState<SourceRef | null>(null);
  // Two fast key presses arrive before `busy` re-renders: guard the rating synchronously.
  const rateLock = useRef(false);
  // Offline: the browser says so, or a rating could not reach the server. Back online clears it.
  const [offline, setOffline] = useOffline();
  const [note, setNote] = useState("");

  const cards = due.data ?? [];
  const card: DueReviewCard | undefined = cards[index];
  useCrumb([L.reviewCrumb(Math.max(0, cards.length - index))]);

  // /reviews/due spans every course: a card may belong to a course other than the selected one.
  // Look the other courses up only when a card is not found in the selected one.
  const current = useMemo<CourseIndex>(
    () => ({ courseId: course?.id, titles: titlesOf([roadmap]), linkable: new Set(roadmap?.nodes.map((n) => n.id) ?? []), pages: pages.data ?? [] }),
    [course?.id, roadmap, pages.data],
  );
  const currentReady = !course || (roadmap !== undefined && !pages.loading);
  const elsewhere = Boolean(card && (card.node_id || card.source_id) && currentReady && !owns(current, card));
  const [wide, setWide] = useState(false);
  useEffect(() => {
    if (elsewhere) setWide(true);
  }, [elsewhere]);
  const otherIds = (courses ?? []).map((c) => c.id).filter((id) => id !== course?.id);
  const others = useAsync<CourseIndex[]>(wide && otherIds.length ? () => Promise.all(otherIds.map(indexCourse)) : null, [wide, otherIds.join("|")]);
  const owner = card && !owns(current, card) ? (others.data?.find((ix) => owns(ix, card)) ?? current) : current;

  const stageTitle = card?.node_id ? owner.titles.get(card.node_id) : undefined;
  // A node of an older roadmap keeps its title as context, but the stage route cannot open it.
  const stageLink = Boolean(stageTitle && card?.node_id && owner.linkable.has(card.node_id));
  // The other courses could not be looked up and the card is not in the selected one.
  const lookupFailed = Boolean(elsewhere && (owner === current ? others.error || others.data?.some((ix) => ix.failed) : owner.failed));
  const page = useMemo(() => (card?.source_id ? owner.pages.find((p) => p.id === card.source_id) : undefined), [card, owner]);
  // Cards without a verified quoted exercise (e.g. generated stages, #407) come with an empty
  // prompt and a placeholder type: show a recall card for the stage, never a blank question.
  const prompt = card?.prompt?.trim() ?? "";
  const cite = page ? `${page.file_name} · p.${page.page}` : card?.source_id ? L.compare : null;

  const rate = async (rating: Rating) => {
    if (!card || rateLock.current) return;
    rateLock.current = true;
    setBusy(true);
    try {
      // No offline queue: ratings need reviewed_at + an idempotency key first (backend gap #431).
      await submitReview(card.item_id, rating, card.node_id ?? undefined);
      setOffline(false);
      setNote(L.reviewedNote(cards.length - index - 1));
      setDone((d) => d + 1);
      setIndex((i) => i + 1);
      setRevealed(false);
    } catch (e) {
      // Unreachable: keep the card and show the offline state instead of a bare error.
      if (e instanceof BackendError && e.status === 0) setOffline(true);
      else toast(errorMessage(e, "Could not save your rating. Try again."));
    } finally {
      rateLock.current = false;
      setBusy(false);
    }
  };

  if (due.loading)
    return (
      <div className="review stack" aria-busy="true">
        <Skeleton height={24} />
        <Skeleton height={260} />
      </div>
    );
  if (due.error)
    return (
      <div className="review">
        <Alert tone="red" action={<Button sm onClick={due.reload}>{L.retry}</Button>}>
          {due.error}
        </Alert>
      </div>
    );
  if (!card)
    return (
      <div className="review">
        <div style={{ marginTop: 40 }}>
          <Empty title={L.doneTitle} action={<Button variant="primary" href={href("roadmap")}>{L.backToRoadmap}</Button>}>
            {L.doneSub(done)}
          </Empty>
        </div>
      </div>
    );

  return (
    <div className="review">
      {offline && (
        <div className="st-offline">
          <Alert icon="⚡">
            <b>{L.offline}</b> {L.offlineSub}
          </Alert>
        </div>
      )}
      {lookupFailed && (
        <div style={{ marginBottom: 12 }}>
          <Alert
            tone="red"
            action={
              <Button sm onClick={others.reload}>
                {L.retry}
              </Button>
            }
          >
            {L.lookupFailed} {others.error}
          </Alert>
        </div>
      )}
      <FlashCard
        id={`${index}`}
        position={L.cardOf(index + 1, cards.length)}
        progress={index / cards.length}
        action={
          <Button variant="ghost" sm href={href("roadmap")}>
            {L.endSession}
          </Button>
        }
        head={
          <>
            <div className="row">
              {prompt && <span className="chip">{L.kinds[card.type] ?? card.type}</span>}
              {stageTitle && !stageLink && (
                <span className="chip" style={{ fontSize: 12 }}>
                  {stageTitle}
                </span>
              )}
              {stageTitle && stageLink && (
                <a
                  className="wiki st-wiki"
                  style={{ fontSize: 12 }}
                  href={href("stage", card.node_id!)}
                  onClick={() => {
                    // The stage screen reads the selected course's roadmap: open the card's own course.
                    if (owner.courseId && owner.courseId !== course?.id) setCourseId(owner.courseId);
                  }}
                >
                  {stageTitle}
                </a>
              )}
            </div>
            {cite && <span className="chip cite">{cite}</span>}
          </>
        }
        prompt={prompt || (stageTitle ? L.recallTitle(stageTitle) : L.recallNoStage)}
        front={prompt ? <Choices choices={card.choices ?? []} /> : stageTitle && <p className="muted">{L.recallBody}</p>}
        back={
          <>
            <div className="kicker" style={{ color: "var(--teal)" }}>
              {L.compare}
            </div>
            {page?.text ? <p className="st-page-snip">{page.text}</p> : null}
            {card.source_id && (
              <Button sm style={{ marginTop: 8 }} onClick={() => setSource({ sourceId: card.source_id, page: page?.page ?? null, label: cite ?? L.compare })}>
                {cite ?? L.compare}
              </Button>
            )}
          </>
        }
        note={note}
        revealed={revealed}
        busy={busy}
        everywhere={!source}
        onReveal={() => setRevealed(true)}
        onRate={(rating) => void rate(rating)}
      />
      <p className="faint" style={{ textAlign: "center", fontSize: 12, marginTop: 14 }}>
        {L.reviewFooter}
      </p>
      {source && <SourcePage courseId={owner.courseId} source={source} onClose={() => setSource(null)} />}
    </div>
  );
}
