import { useEffect, useState } from "react";
import { call, errorMessage, session } from "../api/backend";
import type { Roadmap } from "../api/types";
import "./study-tabs.css";

type Activity = {
  title: string;
  minutes: number;
  reason: string;
  kind: "review" | "study";
  node_id?: string | null;
};

type Day = {
  day: string;
  total_minutes: number;
  free_minutes: number;
  items: Activity[];
  deferred: Activity[];
};

// /today supplies a node ID, but no parent course or roadmap ID.
export async function openScheduledStage(nodeId: string) {
  const origin = location.href;
  const signedIn = session.get();
  const courses = await call<{ id: string }[]>("/courses");
  const results = await Promise.allSettled(
    courses.map(async (course) => {
      const maps = await call<Roadmap[]>(
        `/courses/${encodeURIComponent(course.id)}/roadmaps`,
      );
      const match = maps.find((map) =>
        map.nodes.some((node) => node.id === nodeId),
      );
      return match && { course: course.id, roadmap: match.id };
    }),
  );
  // Moved on, or signed out: a late answer must not put this learner's ids in the tab.
  if (location.href !== origin || session.get() !== signedIn) return;
  for (const result of results) {
    if (result.status !== "fulfilled" || !result.value) continue;
    const url = new URL(origin);
    for (const key of [...url.searchParams.keys()])
      if (key.startsWith("kg_")) url.searchParams.delete(key);
    url.searchParams.delete("course_detail");
    url.searchParams.set("course", result.value.course);
    url.searchParams.set("kg_roadmap", result.value.roadmap);
    url.searchParams.set("kg_node", nodeId);
    url.hash = "roadmap";
    location.assign(url.href);
    return;
  }
  throw new Error("Could not locate this stage in your roadmaps.");
}

export function DailyPlan({
  revision,
  k12 = false,
}: {
  revision: number;
  k12?: boolean;
}) {
  const [plan, setPlan] = useState<Day>();
  const [error, setError] = useState("");
  const [retry, refresh] = useState(0);
  const [stageError, setStageError] = useState("");
  useEffect(() => {
    let active = true;
    setPlan(undefined);
    setError("");
    call<Day>("/today")
      .then((day) => {
        if (!Array.isArray(day.items) || !Array.isArray(day.deferred))
          throw new Error("Daily plan unavailable.");
        if (active) setPlan(day);
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [revision, retry]);
  if (error)
    return (
      <p role="alert">
        {error}{" "}
        <button type="button" onClick={() => refresh((n) => n + 1)}>
          {k12 ? "Thử lại kế hoạch hôm nay" : "Retry daily plan"}
        </button>
      </p>
    );
  if (!plan) return <p role="status">Loading daily plan…</p>;
  const activity = (item: Activity, i: number) => (
    <li key={i}>
      <strong>{item.title}</strong> · {item.minutes} min
      <p>{item.reason}</p>
      {item.node_id && item.kind === "study" && (
        <button
          type="button"
          className="button"
          onClick={() => {
            setStageError("");
            void openScheduledStage(item.node_id!).catch((e) =>
              setStageError(errorMessage(e)),
            );
          }}
        >
          {k12 ? "Mở bước học" : "Open stage"}
        </button>
      )}
    </li>
  );
  return (
    <section aria-label="Daily plan" className="card">
      <p>
        {plan.day} · {plan.total_minutes} of {plan.free_minutes} free minutes
        planned
      </p>
      {plan.items.length ? (
        <ul>{plan.items.map(activity)}</ul>
      ) : (
        <p>
          {k12
            ? "Chưa có phiên học nào cho hôm nay."
            : "No sessions planned for today."}
        </p>
      )}
      {plan.deferred.length > 0 && (
        <details>
          <summary>
            {k12
              ? `Hoạt động dời lại (${plan.deferred.length})`
              : `Deferred activities (${plan.deferred.length})`}
          </summary>
          <ul>{plan.deferred.map(activity)}</ul>
        </details>
      )}
      {stageError && <p role="alert">{stageError}</p>}
    </section>
  );
}
