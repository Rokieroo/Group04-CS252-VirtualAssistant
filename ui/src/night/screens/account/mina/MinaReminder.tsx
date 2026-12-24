import { useCallback, useEffect, useRef, useState } from "react";
import { STUDY_CHANGED } from "../../../../features/mina/events";
import { useApp, useT } from "../../../data/AppData";
import { useAsync } from "../../../data/useAsync";
import { useLivingGraph } from "../../../graph/LivingGraph";
import { navigate, type RouteId } from "../../../router";
import { Alert, Button, IconButton } from "../../../ui/kit";
import { loadUpcoming } from "../../plan/api";
import { useNow, useOpenStage } from "../../plan/common";
import "../account.css";
import { pickReminder, readDismissed, reminderText, saveDismissed } from "./reminder";

const REFRESH_MS = 60_000;

/**
 * Mina's reminder about the learner's schedule (#693): a strip under the top bar, in the page flow
 * so it never covers a control. The next day is loaded at once, so waiting needs no polling.
 */
export function MinaReminder({ route }: { route: RouteId }) {
  const { user, vi } = useApp();
  const graph = useLivingGraph();
  const t = useT();
  const now = useNow();
  const openStage = useOpenStage();
  const [dismissed, setDismissed] = useState(readDismissed);
  const { data, reload } = useAsync(() => loadUpcoming(), []);

  const loadedAt = useRef(Date.now());
  const refresh = useCallback(() => {
    loadedAt.current = Date.now();
    reload();
  }, [reload]);
  const refreshIfOld = useCallback(() => {
    if (Date.now() - loadedAt.current > REFRESH_MS) refresh();
  }, [refresh]);
  useEffect(refreshIfOld, [route, refreshIfOld]);
  useEffect(() => {
    window.addEventListener(STUDY_CHANGED, refresh);
    window.addEventListener("focus", refreshIfOld);
    return () => {
      window.removeEventListener(STUDY_CHANGED, refresh);
      window.removeEventListener("focus", refreshIfOld);
    };
  }, [refresh, refreshIfOld]);

  // Schedule already lists its sessions, check-ins and tasks.
  if (!user || !data || route === "schedule" || graph.building || graph.exploring) return null;
  const reminder = pickReminder(data, user.id, now, dismissed);
  if (!reminder) return null;

  const { kind, id, nodeId, more, keys } = reminder;
  const dismiss = () => {
    saveDismissed(keys);
    setDismissed((d) => [...d, ...keys]);
    document.getElementById("view")?.focus({ preventScroll: true });
  };
  const toStage = kind === "start" && nodeId;
  const open = () => {
    dismiss();
    const inSchedule = () => navigate("schedule", more ? undefined : id);
    if (toStage) void openStage(toStage).catch(inSchedule);
    else inSchedule();
  };
  return (
    <div className="acc-reminder">
      <Alert
        tone="teal"
        icon="✦"
        action={
          <div className="row">
            <Button sm onClick={open}>
              {toStage ? t("Open stage", "Mở chặng") : kind === "missed" ? t("Check in", "Điểm danh") : t("Open Schedule", "Mở lịch học")}
            </Button>
            <IconButton label={t("Dismiss reminder", "Bỏ qua lời nhắc")} onClick={dismiss}>
              ✕
            </IconButton>
          </div>
        }
      >
        <b>Mina:</b> {reminderText(reminder, now, user.timezone, vi)}
      </Alert>
    </div>
  );
}
