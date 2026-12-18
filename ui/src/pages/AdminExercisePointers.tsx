import { safeUrl } from "../api/personalLibrary";
import { useEffect, useState, type FormEvent } from "react";
import {
  addExercisePointer,
  CATALOG_LICENSES,
  fetchExercisePointers,
  removeExercisePointer,
  type AdminExercisePointer,
  type ExercisePointerIn,
} from "../api/catalog";

const EMPTY: ExercisePointerIn = {
  provider: "openstax",
  title: "",
  url: "",
  section: "",
  exercises: "",
  license: "CC-BY-NC-SA-4.0",
  no_ai_ingest: true,
  subjects: [],
};

const TEXT_FIELDS: { key: "provider" | "title" | "url" | "section" | "exercises"; label: string; hint: string }[] = [
  { key: "provider", label: "Provider", hint: "an id in catalog_sources.yaml" },
  { key: "title", label: "Book or course", hint: "Introduction to Computer Science" },
  { key: "url", label: "Exercise page URL", hint: "https://openstax.org/books/…" },
  { key: "section", label: "Section", hint: "chapter 2, section 2.4" },
  { key: "exercises", label: "Which exercises", hint: "exercises 3-7" },
];

/**
 * #227: point learners to a source's own exercises without storing them. The form has
 * no field for a question or an answer; the API refuses one, and links off the
 * provider's domains. Each link is checked daily with HEAD only.
 */
export function AdminExercisePointers() {
  const [pointers, setPointers] = useState<AdminExercisePointer[]>([]);
  const [draft, setDraft] = useState<ExercisePointerIn>(EMPTY);
  const [subjects, setSubjects] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Until the list arrives, an add could be overwritten by the older response.
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    fetchExercisePointers()
      .then(setPointers)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load pointers."))
      .finally(() => setLoaded(true));
  }, []);

  const add = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      const saved = await addExercisePointer({
        ...draft,
        subjects: subjects.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setPointers((list) => [...list.filter((p) => p.id !== saved.id), saved]);
      setDraft(EMPTY);
      setSubjects("");
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the pointer.");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (pointer: AdminExercisePointer) => {
    setBusy(true);
    try {
      await removeExercisePointer(pointer.id);
      setPointers((list) => list.filter((p) => p.id !== pointer.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove the pointer.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="acp-pointers" aria-labelledby="acp-pointers-title">
      <h3 id="acp-pointers-title" className="acp-section-title">
        Exercise pointers
      </h3>
      <p className="sm muted">
        For sources we may only link to: say where the exercises are, never what they say.
      </p>
      {error && (
        <p role="alert" className="row-error">
          {error}
        </p>
      )}

      {pointers.length > 0 && (
        <ul className="acp-pointer-list">
          {pointers.map((pointer) => {
            const link = safeUrl(pointer.url);
            return (
            <li key={pointer.id}>
              {link ? (
                <a href={link} target="_blank" rel="noopener noreferrer">
                  {pointer.title}: {pointer.exercises}, {pointer.section}
                </a>
              ) : (
                <span>
                  {pointer.title}: {pointer.exercises}, {pointer.section}
                </span>
              )}
              <span className="sm muted">
                {" "}
                · {pointer.subjects.join(", ")} · {pointer.license}
                {pointer.no_ai_ingest && " · no AI ingest"} ·{" "}
                {pointer.alive
                  ? `link ${pointer.http_status ?? "not checked yet"}`
                  : `dead link (${pointer.http_status ?? "no answer"}), hidden`}
              </span>
              <button
                type="button"
                className="acp-preset-btn"
                disabled={busy}
                onClick={() => void remove(pointer)}
              >
                Remove
              </button>
            </li>
            );
          })}
        </ul>
      )}

      <form className="acp-edit-grid" onSubmit={(event) => void add(event)}>
        {TEXT_FIELDS.map(({ key, label, hint }) => (
          <div className="acp-form-field" key={key}>
            <label htmlFor={`pointer-${key}`}>{label}</label>
            <input
              id={`pointer-${key}`}
              className="acp-input"
              required
              placeholder={hint}
              value={draft[key]}
              onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
            />
          </div>
        ))}
        <div className="acp-form-field">
          <label htmlFor="pointer-license">License</label>
          <select
            id="pointer-license"
            className="acp-select"
            value={draft.license}
            onChange={(e) => setDraft({ ...draft, license: e.target.value })}
          >
            {CATALOG_LICENSES.map((license) => (
              <option key={license} value={license}>
                {license}
              </option>
            ))}
          </select>
        </div>
        <div className="acp-form-field">
          <label htmlFor="pointer-subjects">Subjects (comma-separated)</label>
          <input
            id="pointer-subjects"
            className="acp-input"
            required
            placeholder="ct.framing, ct.ladder"
            value={subjects}
            onChange={(e) => setSubjects(e.target.value)}
          />
        </div>
        <label className="acp-form-field">
          <span>
            <input
              type="checkbox"
              checked={draft.no_ai_ingest}
              onChange={(e) => setDraft({ ...draft, no_ai_ingest: e.target.checked })}
            />{" "}
            The source forbids feeding it to AI (no_ai_ingest)
          </span>
        </label>
        <button type="submit" className="acp-btn-verify" disabled={busy || !loaded}>
          Add pointer
        </button>
      </form>
    </section>
  );
}
