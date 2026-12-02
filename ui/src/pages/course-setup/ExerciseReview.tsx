import { useEffect, useState } from "react";
import { CitedHelp } from "./CitedHelp";
import { Button } from "../../components/Button";
import {
  fetchExerciseReview,
  reviewExercise,
  type ReviewExercise,
} from "../../api/exercises";

/**
 * #226: the exercises quoted word for word from the learner's own files on this node.
 * The learner checks each against its page and removes a wrong one before practising;
 * removed ones stay listed so they can be brought back. A node with none shows nothing
 * here, only its verified reading: no quiz is made up to fill the gap.
 */
export function ExerciseReview({
  nodeId,
  onOpenMaterialPage,
}: {
  nodeId: string;
  onOpenMaterialPage?: (sourceId: string, page: number) => void;
}) {
  const [items, setItems] = useState<ReviewExercise[]>([]);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setItems([]);
    setError("");
    fetchExerciseReview(nodeId)
      .then((found) => live && setItems(found))
      .catch(
        (err) =>
          live &&
          setError(
            err instanceof Error ? err.message : "Could not load exercises.",
          ),
      );
    return () => {
      live = false;
    };
  }, [nodeId]);

  const toggle = async (item: ReviewExercise) => {
    setBusyId(item.id);
    try {
      const updated = await reviewExercise(nodeId, item.id, !item.removed);
      setItems((list) => list.map((i) => (i.id === updated.id ? updated : i)));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save.");
    } finally {
      setBusyId(null);
    }
  };

  if (error)
    return (
      <p role="alert" className="row-error">
        {error}
      </p>
    );
  if (!items.length) return null;

  const kept = items.filter((item) => !item.removed).length;
  return (
    <section
      className="core-exercise-review"
      aria-label="Exercises from your material"
    >
      <h4 className="core-sources-heading">
        Exercises from your material ({kept} of {items.length} kept)
      </h4>
      <p className="sm muted">
        Quoted word for word from your files. Check each against its page and
        remove any that came out wrong before you practise.
      </p>
      <ol>
        {items.map((item) => {
          const { source_id: sourceId, page, title } = item.citation;
          return (
            <li key={item.id} className={item.removed ? "removed" : undefined}>
              {!item.removed && <CitedHelp nodeId={nodeId} item={item}/>}
              <p className="core-exercise-prompt">
                <strong>{item.location}</strong> {item.prompt}
              </p>
              {item.choices.length > 0 && (
                <ol type="A">
                  {item.choices.map((choice, index) => (
                    <li key={index}>{choice}</li>
                  ))}
                </ol>
              )}
              {item.answer && (
                <details>
                  <summary>Answer in your file</summary>
                  {item.answer}
                </details>
              )}
              <div className="core-exercise-actions">
                <span className="sm muted">
                  {title}
                  {page ? ` · page ${page}` : ""}
                </span>
                {onOpenMaterialPage && sourceId && page && (
                  <Button onClick={() => onOpenMaterialPage(sourceId, page)}>
                    Open page {page}
                  </Button>
                )}
                <Button
                  disabled={busyId === item.id}
                  onClick={() => void toggle(item)}
                >
                  {`${item.removed ? "Restore" : "Remove"} ${item.location}`}
                </Button>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
