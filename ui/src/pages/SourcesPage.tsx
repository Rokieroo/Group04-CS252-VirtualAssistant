import "./personal-learning.css";
import { useEffect, useState } from "react";
import { SourcePageDialog } from "./course-setup/SourcePageDialog";
import { Button } from "../components/Button";
import { pageLabels, type Page } from "../navigation";
import { call, errorMessage } from "../api/backend";
import { editLibrary, savedKind, type LibraryItem } from "../api/personalLibrary";

function SavedItem({
  item,
  onChange,
}: {
  item: LibraryItem;
  onChange: (item: LibraryItem) => void;
}) {
  const [reading, setReading] = useState(false);
  const [note, setNote] = useState(item.note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(change: Parameters<typeof editLibrary>[2]) {
    setBusy(true);
    setError("");
    try {
      await editLibrary(item.node_id, item.source_key, change);
      onChange({ ...item, ...change });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  const currentSearch = new URLSearchParams(location.search);
  const query = new URLSearchParams({
    ...(currentSearch.has("sample")
      ? { sample: currentSearch.get("sample") || "1" }
      : {}),
    course: item.course_id,
    kg_roadmap: item.roadmap_id,
    kg_node: item.node_id,
  });
  return (
    <article className="card core-panel">
      <h3>{item.title}</h3>
      {item.url && /^https?:\/\//i.test(item.url) && (
        <a href={item.url} target="_blank" rel="noreferrer">
          Open source
        </a>
      )}
      {item.page != null && (
        <button onClick={() => setReading(true)}>Read page {item.page}</button>
      )}
      {reading && item.page != null && (
        <SourcePageDialog
          courseId={item.course_id}
          sourceId={item.source_key}
          page={item.page}
          onClose={() => setReading(false)}
        />
      )}
      <p>
        {item.course_title} ·{" "}
        <a href={`?${query}#roadmap`}>{item.node_title}</a>
      </p>
      <fieldset disabled={busy}>
        <legend>
          {item.state === "hidden"
            ? "Hidden"
            : item.state === "pinned"
              ? "Pinned"
              : "Notes"}
        </legend>
        <label>
          Notes for this source in this stage
          <textarea
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
        <div className="core-actions">
          <button
            disabled={note.trim() === item.note}
            onClick={() => save({ note: note.trim() })}
          >
            Save note
          </button>
          <button
            onClick={() =>
              save({ state: item.state === "pinned" ? "none" : "pinned" })
            }
          >
            {item.state === "pinned" ? "Unpin" : "Pin source"}
          </button>
          <button
            onClick={() =>
              save({ state: item.state === "hidden" ? "none" : "hidden" })
            }
          >
            {item.state === "hidden" ? "Show again" : "Hide source"}
          </button>
        </div>
      </fieldset>
      {error && <p role="alert">{error}</p>}
    </article>
  );
}

export function SourcesPage({
  go,
  live = false,
  courseId,
  titleSearch = "",
  resourceKind,
}: {
  go: (page: Page) => void;
  live?: boolean;
  courseId?: string;
  titleSearch?: string;
  resourceKind?: string;
}) {
  const [items, setItems] = useState<LibraryItem[] | null>(null),
    [error, setError] = useState(""),
    [revision, refresh] = useState(0);
  const [search, setSearch] = useState(""),
    [filter, setFilter] = useState("");
  useEffect(() => {
    if (!live) return;
    let active = true;
    setError("");
    setItems(null);
    call<LibraryItem[]>("/me/library")
      .then((data) => {
        if (active) setItems(data);
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [live, revision]);
  if (!live)
    return (
      <section className="card empty">
        <h3>No saved sources yet</h3>
        <Button onClick={() => go("Roadmap")}>Open {pageLabels.Roadmap}</Button>
      </section>
    );
  const visible = items?.filter(
    (i) =>
      (!resourceKind || savedKind(i) === resourceKind) &&
      (!courseId || i.course_id === courseId) &&
      i.title.toLocaleLowerCase().includes(titleSearch.trim().toLocaleLowerCase()) &&
      (!filter || filter === i.state) &&
      i.course_title
        .toLocaleLowerCase()
        .includes(search.trim().toLocaleLowerCase()),
  );
  return (
    <section className="personal-library" aria-label="Personal library">
      <h2>Personal library</h2>
      {error ? (
        <p role="alert">
          {error} <button onClick={() => refresh((r) => r + 1)}>Retry</button>
        </p>
      ) : items === null ? (
        <p role="status">Loading sources…</p>
      ) : (
        <>
          <label>
            Search by course{" "}
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <label>
            Status{" "}
            <select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="">All</option>
              <option value="pinned">Pinned</option>
              <option value="hidden">Hidden</option>
            </select>
          </label>
          {!visible?.length && (
            <p>
              {items.length
                ? "No matching sources."
                : "No saved sources yet. Open a stage on your roadmap to pin a source."}
            </p>
          )}
          {visible?.map((item) => (
            <SavedItem
              key={JSON.stringify([item.node_id, item.source_key])}
              item={item}
              onChange={(next) =>
                setItems(
                  (old) =>
                    old?.flatMap((i) =>
                      i.node_id === next.node_id &&
                      i.source_key === next.source_key
                        ? next.state === "none" && !next.note
                          ? []
                          : [next]
                        : [i],
                    ) ?? [],
                )
              }
            />
          ))}
          <Button onClick={() => go("Roadmap")}>Open roadmap</Button>
        </>
      )}
    </section>
  );
}
