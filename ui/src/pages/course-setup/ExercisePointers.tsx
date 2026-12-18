import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../../components/Button";
import {
  fetchExercisePointers,
  reviewExercisePointer,
  type ExercisePointer,
  type PointerRating,
} from "../../api/exercises";
import { safeUrl } from "../../api/personalLibrary";

// FSRS ratings 1-4 (Again, Hard, Good, Easy), worded as the learner's own confidence.
const RATINGS: { rating: PointerRating; label: string }[] = [
  { rating: 1, label: "Not yet" },
  { rating: 2, label: "Shaky" },
  { rating: 3, label: "Confident" },
  { rating: 4, label: "Easy" },
];

const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric" });

/**
 * #227: exercises in a source we may only link to (e.g. OpenStax, CC BY-NC-SA).
 * The learner does them there, then rates their own confidence; the rating is
 * scheduled like a review card and counts toward this node's mastery.
 */
export function ExercisePointers({ nodeId }: { nodeId: string }) {
  const [pointers, setPointers] = useState<ExercisePointer[]>([]);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const request = useRef(0); // only the newest load may replace the list
  const visit = useRef(0); // bumped per node shown: a save may finish after a switch

  const load = useCallback(async () => {
    const id = ++request.current;
    try {
      const found = await fetchExercisePointers(nodeId);
      if (id === request.current) setPointers(found);
    } catch (err) {
      if (id === request.current)
        setError(err instanceof Error ? err.message : "Could not load exercises.");
    }
  }, [nodeId]);

  useEffect(() => {
    visit.current++;
    setPointers([]);
    setError("");
    void load();
  }, [load]);

  const rate = async (pointer: ExercisePointer, rating: PointerRating) => {
    const started = visit.current;
    setBusyId(pointer.id);
    try {
      const updated = await reviewExercisePointer(nodeId, pointer.id, rating);
      if (started !== visit.current) return; // saved during an earlier visit
      request.current++; // a load that started before this save holds the old rating
      setPointers((list) => list.map((p) => (p.id === updated.id ? updated : p)));
      setError("");
    } catch (err) {
      if (started !== visit.current) return;
      setError(err instanceof Error ? err.message : "Could not save.");
      await load(); // the rating may have been saved: show what was before another try
    } finally {
      setBusyId(null);
    }
  };

  const reload = () => {
    setError("");
    void load();
  };

  if (!pointers.length && !error) return null;

  return (
    <section className="core-exercise-pointers" aria-label="Exercises to do in the source">
      <h4 className="core-sources-heading">Exercises to do in the source</h4>
      {error && (
        <div role="alert" className="row-error core-exercise-actions">
          <span>{error}</span>
          <Button onClick={reload}>Reload</Button>
        </div>
      )}
      <ul>
        {pointers.map((pointer) => {
          const licenseHref = safeUrl(pointer.license_url);
          const openHref = safeUrl(pointer.url);
          return (
          <li key={pointer.id}>
            <p>
              Do {pointer.exercises} at the end of {pointer.section} of{" "}
              <cite>{pointer.title}</cite> ({pointer.provider},{" "}
              {licenseHref ? (
                <a href={licenseHref} target="_blank" rel="noopener noreferrer">
                  {pointer.license_name}
                </a>
              ) : (
                pointer.license_name
              )}
              ).
            </p>
            {openHref ? (
              <a
                className="core-pointer-open"
                href={openHref}
                target="_blank"
                rel="noopener noreferrer"
              >
                Open in {pointer.provider}
              </a>
            ) : (
              <span className="core-pointer-open">{pointer.provider}</span>
            )}
            <div
              className="core-exercise-actions"
              role="group"
              aria-label={`How confident are you after ${pointer.exercises}?`}
            >
              <span className="sm muted">Done? How confident are you now?</span>
              {RATINGS.map(({ rating, label }) => (
                <Button
                  key={rating}
                  primary={pointer.review?.rating === rating}
                  disabled={busyId === pointer.id}
                  onClick={() => void rate(pointer, rating)}
                >
                  {label}
                </Button>
              ))}
            </div>
            {pointer.review && (
              <p className="sm muted" role="status">
                Last rated {RATINGS[pointer.review.rating - 1].label.toLowerCase()}{" "}
                · review again on {day(pointer.review.due_at)}
              </p>
            )}
          </li>
          );
        })}
      </ul>
    </section>
  );
}
