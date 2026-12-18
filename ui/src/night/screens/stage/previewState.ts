import { previewState } from "../../data/previewState";

/** Stage status the learner set in preview (mark as studied, passed check). */
export function previewStatus(nodeId: string): string | undefined {
  return previewState.read<Record<string, string>>("stage.status", {})[nodeId];
}

export function setPreviewStatus(nodeId: string, status: string) {
  previewState.write("stage.status", { ...previewState.read<Record<string, string>>("stage.status", {}), [nodeId]: status });
}

/** Files the learner added to a stage in preview (names only; nothing is uploaded). */
export function previewFiles(nodeId: string): string[] {
  return previewState.read<Record<string, string[]>>("stage.files", {})[nodeId] ?? [];
}

export function setPreviewFiles(nodeId: string, files: string[]) {
  previewState.write("stage.files", { ...previewState.read<Record<string, string[]>>("stage.files", {}), [nodeId]: files });
}
