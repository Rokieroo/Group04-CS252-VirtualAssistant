import { useRef, useState, type DragEvent } from "react";
import { errorMessage } from "../../../api/backend";
import { uploadSource } from "../../../api/courses";
import { decideMaterial, nodeMaterials, pageRanges, type MaterialFile } from "../../../api/materials";
import { UPLOAD_ACCEPT } from "../../../concepts";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { Alert, Button, Card, Skeleton, useToast } from "../../ui/kit";
import { attachUpload } from "./api";
import { formatUploadError, unreadableNote, unreadablePages, useLabels } from "./labels";
import { previewFiles, setPreviewFiles } from "./preview";

/**
 * My files tab: the learner's slides, notes and past exams on this stage. Uploads go to the
 * course (POST /courses/{id}/sources) and every page is attached to this stage; suggested pages
 * wait for one tap. In preview nothing is uploaded: the names are kept for this tab only.
 */
export function countStageFiles(files: readonly MaterialFile[]): number {
  return new Set(
    files
      .filter((f) => f.status === "attached" || f.status === "suggested")
      .map((f) => f.file_name),
  ).size;
}

/** `version` changes when the stage's files changed elsewhere (attached from Practice): the list is read again. */
export function MyFiles({ nodeId, version = 0, onChanged, onCount }: { nodeId: string; version?: number; onChanged?: () => void; onCount?: (n: number) => void }) {
  const L = useLabels();
  const toast = useToast();
  const { course, mode } = useApp();
  const { data, error, loading, reload } = useAsync<MaterialFile[]>(
    () =>
      nodeMaterials(nodeId).then((f) => {
        onCount?.(countStageFiles(f));
        return f;
      }),
    [nodeId, version],
  );
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  // Per stage: StageView is keyed by the node, so another stage starts with an empty list.
  const [unreadable, setUnreadable] = useState<Record<string, number[]>>({});
  /** The file is gone, or its new version can be read: an earlier warning no longer holds. */
  const forgetUnreadable = (name: string) => setUnreadable(({ [name]: _forgotten, ...rest }) => rest);

  const add = async (files: File[]) => {
    if (!files.length || !course) return;
    let added = 0;
    const same: string[] = [];
    const unreadableNow: Record<string, number[]> = {};
    for (const f of files) {
      setBusy(f.name);
      try {
        if (mode === "preview") {
          setPreviewFiles(nodeId, [...previewFiles(nodeId).filter((n) => n !== f.name), f.name]);
          added++;
        } else {
          // The server sanitises the file name; its pages are stored under the name it returns.
          const up = await uploadSource(course.title, f, course.id);
          const name = up.file_name || f.name;
          // The same file again keeps the pages of it that this stage has (#626).
          if (up.unchanged && data?.some((x) => x.file_name === name && x.status === "attached")) same.push(name);
          else {
            await attachUpload(course.id, nodeId, name);
            added++;
          }
          const bad = unreadablePages(up);
          if (bad) unreadableNow[name] = bad;
          else forgetUnreadable(name);
        }
      } catch (e) {
        toast(formatUploadError(e, f.name, L));
      }
    }
    setBusy(null);
    setUnreadable((prev) => ({ ...prev, ...unreadableNow }));
    if (added || same.length) {
      toast(unreadableNote(unreadableNow, L) || (added ? L.added(added) : L.unchanged(same.join(", "))));
      reload();
      onChanged?.();
    }
  };

  const decide = async (file: MaterialFile, attached: boolean) => {
    try {
      if (mode === "preview" && previewFiles(nodeId).includes(file.file_name)) setPreviewFiles(nodeId, previewFiles(nodeId).filter((n) => n !== file.file_name));
      else await decideMaterial(nodeId, file, attached);
      if (!attached) forgetUnreadable(file.file_name);
      reload();
      onChanged?.();
    } catch (e) {
      toast(errorMessage(e, L.updateFileFailed));
    }
  };

  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    void add([...e.dataTransfer.files]);
  };

  const attached = (data ?? []).filter((f) => f.status === "attached");
  const suggested = (data ?? []).filter((f) => f.status === "suggested");
  return (
    <Card>
      {loading && <Skeleton height={48} />}
      {error && (
        <Alert tone="red" action={<Button sm onClick={reload}>{L.retry}</Button>}>
          {error}
        </Alert>
      )}
      {Object.keys(unreadable).length > 0 && (
        <div style={{ marginBottom: 10 }} data-testid="unreadable-warning">
          <Alert>{unreadableNote(unreadable, L)}</Alert>
        </div>
      )}
      {!loading && !error && !attached.length && !suggested.length && <p className="muted" style={{ margin: "0 0 10px" }}>{L.filesEmpty}</p>}
      {attached.map((f) => {
        const badPages = unreadable[f.file_name];
        const noText = badPages !== undefined;
        return (
          <div className="pr-row" key={f.file_name} data-testid="stage-file">
            <span
              className="mat-ic"
              style={{ background: noText ? "var(--amber)" : "var(--teal)", color: "var(--ink)", border: 0 }}
              aria-hidden="true"
            >
              {noText ? "!" : "✓"}
            </span>
            <span style={{ flex: 1 }}>
              {f.file_name}
              {f.pages.length > 0 && <span className="faint"> · p.{pageRanges(f.pages.map((p) => p.page))}</span>}
              {noText && (
                <span className="faint">
                  {" · "}
                  {badPages.length ? `${L.unreadableTag} (p.${pageRanges(badPages)})` : L.unreadableTag}
                </span>
              )}
            </span>
            <Button sm variant="ghost" onClick={() => void decide(f, false)}>
              {L.remove}
            </Button>
          </div>
        );
      })}
      {suggested.map((f) => (
        <div className="pr-row" key={"s:" + f.file_name}>
          <span className="mat-ic" aria-hidden="true">
            ?
          </span>
          <span style={{ flex: 1 }}>
            {L.belongs(f.file_name)}
            {f.pages.length > 0 && <span className="faint"> · p.{pageRanges(f.pages.map((p) => p.page))}</span>}
          </span>
          <Button sm onClick={() => void decide(f, true)}>
            {L.attach}
          </Button>
          <Button sm variant="ghost" onClick={() => void decide(f, false)}>
            {L.skip}
          </Button>
        </div>
      ))}
      <div
        className={`drop mini${over ? " over" : ""}`}
        style={{ marginTop: 12 }}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={drop}
      >
        <b>{L.dropTitle}</b>
        <div className="faint" style={{ fontSize: 12 }}>
          {busy ? L.uploading(busy) : L.dropSub}
        </div>
        <Button sm style={{ marginTop: 10 }} disabled={Boolean(busy) || !course} onClick={() => input.current?.click()}>
          {L.choose}
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          aria-label={L.choose}
          accept={UPLOAD_ACCEPT}
          onChange={(e) => {
            void add([...(e.target.files ?? [])]);
            e.target.value = "";
          }}
        />
      </div>
    </Card>
  );
}
