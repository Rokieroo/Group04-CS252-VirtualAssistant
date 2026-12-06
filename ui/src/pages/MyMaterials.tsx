import { useEffect, useRef, useState } from "react";
import { API_ORIGIN, call, errorMessage, session } from "../api/backend";
import { SourcePageDialog } from "./course-setup/SourcePageDialog";

import {
  fileInventory,
  assignPage,
  rememberJob,
  type FilePage as Page,
  type Inventory,
} from "../api/courseFiles";
const labels: Record<string, string> = {
  uploaded: "Uploaded",
  queued: "Queued",
  running: "Processing",
  done: "Ready",
  failed: "Processing failed",
  awaiting_roadmap: "Waiting for a roadmap",
};

export function MyMaterials({ courseId, readOnly = false, onUploaded }: { courseId: string; readOnly?: boolean; onUploaded?: () => void }) {
  const path = "/courses/" + encodeURIComponent(courseId);
  const [inventory, setInventory] = useState<Inventory>();
  const [revision, refresh] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [reading, setReading] = useState<Page>();
  const [retryFile, setRetryFile] = useState<{
    file: File;
    replace?: string;
  }>();
  const upload = useRef<XMLHttpRequest | null>(null);
  // Only the newest inventory load may apply, so a slow poll cannot undo a save.
  const loads = useRef(0);
  useEffect(
    () => () => {
      upload.current?.abort();
    },
    [],
  );
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const load = ++loads.current;
    fileInventory(path)
      .then((data) => {
        if (!active || load !== loads.current) return;
        setInventory(data);
        if (data.files.some((f) => ["running", "queued"].includes(f.status)))
          timer = setTimeout(() => refresh((n) => n + 1), 3000);
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [path, revision]);
  async function mutate(action: () => Promise<unknown>) {
    setError("");
    setBusy(true);
    try {
      await action();
    } catch (e) {
      setError(errorMessage(e));
    }
    // Saves stay disabled until fresh links arrive, so a second save never sends stale ones.
    const load = ++loads.current;
    try {
      const data = await fileInventory(path);
      if (load === loads.current) {
        setInventory(data);
        // This load may have superseded a poll; resume polling while jobs run.
        if (data.files.some((f) => ["running", "queued"].includes(f.status)))
          refresh((n) => n + 1);
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  function send(file: File, replace?: string) {
    if (
      (replace || inventory?.files.some((f) => f.name === file.name)) &&
      !window.confirm(
        "Replace " + (replace ?? file.name) + " and its extracted exercises?",
      )
    )
      return;
    const name = replace ?? file.name;
    if (inventory?.reservedNames.includes(name)) {
      setError("A syllabus uses this filename. Choose a different name.");
      return;
    }
    if (
      replace &&
      file.name.split(".").pop()?.toLowerCase() !==
        replace.split(".").pop()?.toLowerCase()
    ) {
      setError("Choose a replacement with the same file format.");
      return;
    }
    const request = new XMLHttpRequest();
    upload.current = request;
    setProgress(0);
    setError("");
    setRetryFile(undefined);
    request.open("POST", API_ORIGIN + "/api/v1" + path + "/sources");
    request.setRequestHeader("Authorization", "Bearer " + session.get());
    request.upload.onprogress = (e) => {
      if (e.lengthComputable)
        setProgress(Math.round((100 * e.loaded) / e.total));
    };
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) {
        rememberJob(path, name, request.response?.mapping_job_id);
        onUploaded?.();
        refresh((n) => n + 1);
        if (request.response?.warning === "scanned_pdf")
          setError(
            "The scan has little readable text. Check the extracted pages.",
          );
      } else {
        setError(
          request.response?.detail === "file_too_large"
            ? "File exceeds the 20 MB limit."
            : request.status === 415
              ? "Unsupported file format."
              : "Upload failed. Check the file and retry.",
        );
        setRetryFile({ file, replace });
      }
    };
    request.onerror = () => {
      setError("Upload interrupted.");
      setRetryFile({ file, replace });
    };
    request.onabort = () => {
      setRetryFile({ file, replace });
      refresh((n) => n + 1);
    };
    request.onloadend = () => {
      upload.current = null;
      setProgress(null);
    };
    request.responseType = "json";
    const form = new FormData();
    form.append("file", file, name);
    form.append("kind", "material");

    request.send(form);
  }
  return (
    <section className="card core-panel" aria-label="My materials">
      <h2>My materials</h2>
      {error && (
        <p role="alert">
          {error}{" "}
          <button
            onClick={() => {
              setError("");
              refresh((n) => n + 1);
            }}
          >
            Refresh files
          </button>
        </p>
      )}
      <label>
        Upload or replace a course file{" "}
        <input
          type="file"
          disabled={readOnly || !inventory || busy || progress !== null}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) send(file);
          }}
        />
      </label>
      {progress !== null && (
        <div role="status">
          <progress aria-label="Upload progress" max={100} value={progress} />
          {progress < 100 ? (
            <button onClick={() => upload.current?.abort()}>
              Cancel transfer
            </button>
          ) : (
            "Processing upload…"
          )}
        </div>
      )}
      {retryFile && (
        <button onClick={() => send(retryFile.file, retryFile.replace)}>
          Retry {retryFile.file.name}
        </button>
      )}
      {!inventory && !error && <p role="status">Loading files…</p>}
      {inventory?.files.length === 0 && <p>No course materials yet.</p>}
      {inventory?.files.map((file) => (
        <details key={file.name}>
          <summary>
            {file.name} · {labels[file.status] ?? file.status} ·{" "}
            {file.pages.length} pages · {file.exercise_count} mapped exercises
          </summary>
          <label>
            Replace {file.name}{" "}
            <input
              type="file"
              disabled={readOnly || busy || progress !== null}
              onChange={(event) => {
                const next = event.target.files?.[0];
                event.target.value = "";
                if (next) send(next, file.name);
              }}
            />
          </label>
          {file.pages.map((page) => (
            <div key={page.id}>
              <button onClick={() => setReading(page)}>
                Read page {page.number}
              </button>
              <p>
                {page.links
                  .map(
                    (link) =>
                      (inventory.nodes.find((n) => n.id === link.node_id)
                        ?.title ?? "Stage") +
                      " (" +
                      Math.round(link.confidence * 100) +
                      "%" +
                      (link.needs_review ? ", needs review" : "") +
                      ")",
                  )
                  .join(", ") || "No stage assigned"}
              </p>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const node_id = new FormData(e.currentTarget).get("stage");
                  void mutate(() => assignPage(page, String(node_id || "")));
                }}
              >
                <label>
                  Stage for page {page.number}{" "}
                  <select
                    key={page.links.map((l) => l.node_id).join(",")}
                    name="stage"
                    defaultValue={page.links[0]?.node_id ?? ""}
                  >
                    <option value="">No stage</option>
                    {inventory.nodes.map((n) => (
                      <option key={n.id} value={n.id}>
                        {n.title}
                      </option>
                    ))}
                  </select>
                </label>
                <button disabled={readOnly || busy || !inventory.nodes.length}>
                  Save page assignment
                </button>
              </form>
            </div>
          ))}
          <button
            disabled={readOnly || busy || progress !== null}
            onClick={() => {
              if (
                window.confirm(
                  "Delete " + file.name + ", its pages and private exercises?",
                )
              )
                void mutate(async () => {
                  await call(
                    path + "/sources/" + encodeURIComponent(file.name),
                    { method: "DELETE" },
                  );
                  rememberJob(path, file.name);
                  onUploaded?.();
                });
            }}
          >
            Delete file
          </button>
        </details>
      ))}
      {reading && (
        <SourcePageDialog
          courseId={courseId}
          sourceId={reading.id}
          page={reading.number}
          onClose={() => setReading(undefined)}
        />
      )}
    </section>
  );
}
