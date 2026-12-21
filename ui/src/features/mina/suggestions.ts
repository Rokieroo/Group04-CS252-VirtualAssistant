import { useEffect, useState } from "react";
import { call } from "../../api/backend";
import type { CourseInsightsOut } from "../../api/pathlyV1Mock";
import { DEFAULT_PASS_THRESHOLD_PCT } from "../../api/types";
import { STUDY_CHANGED } from "./events";

export function reviewPrompt(insight: CourseInsightsOut, courseId: string, k12 = false) {
  if (insight.course_id !== courseId) return "";
  const score = insight.last_test_score_pct;
  const rawThreshold = (insight as CourseInsightsOut & { threshold_pct?: unknown }).threshold_pct;
  const threshold =
    typeof rawThreshold === "number" && Number.isFinite(rawThreshold)
      ? rawThreshold
      : DEFAULT_PASS_THRESHOLD_PCT;
  if (typeof score === "number" && score >= 0 && score < threshold) {
    return k12
      ? "Mình đạt " + score + "% trong bài kiểm tra vừa rồi. Giúp mình ôn lại phần chưa hiểu nhé."
      : "I scored " + score + "% on my last test. Help me review the parts I missed.";
  }
  if (insight.tone !== "nudge") return "";
  return (k12 ? insight.message_vi : insight.message_en || insight.message_vi) || "";
}

async function loadSuggestion(courseId: string | undefined, k12: boolean) {
  if (courseId) {
    const insight = await call<CourseInsightsOut>("/courses/" + encodeURIComponent(courseId) + "/insights");
    return reviewPrompt(insight, courseId, k12);
  }
  const plan = await call<{ items: { title: string }[] }>("/today");
  const title = plan.items?.[0]?.title;
  if (!title) return "";
  return k12 ? "Giúp mình lên kế hoạch học " + title + " hôm nay nhé."
    : "Help me plan today's study session for " + title + ".";
}

// Refresh on meaningful activity, without polling or loading chat history in the background.
export function useStudySuggestion(courseId: string | undefined, k12: boolean) {
  const [result, setResult] = useState<{ scope: string; text: string }>();
  const [dismissed, setDismissed] = useState<Set<string>>(() => new Set());
  const scope = JSON.stringify([courseId, k12]);
  useEffect(() => {
    let generation = 0;
    let lastLoad = 0;
    let timer: number;
    function schedule() {
      const current = ++generation;
      window.clearTimeout(timer);
      timer = window.setTimeout(async () => {
        lastLoad = Date.now();
        try {
          const text = await loadSuggestion(courseId, k12);
          if (generation === current) setResult({ scope, text });
        } catch {
          if (generation === current) setResult(undefined);
        }
      }, 300);
    }
    function onFocus() {
      if (Date.now() - lastLoad > 60000) schedule();
    }
    schedule();
    window.addEventListener(STUDY_CHANGED, schedule);
    window.addEventListener("focus", onFocus);
    return () => {
      generation++;
      window.clearTimeout(timer);
      window.removeEventListener(STUDY_CHANGED, schedule);
      window.removeEventListener("focus", onFocus);
    };
  }, [scope, courseId, k12]);

  const text = result?.scope === scope ? result.text : "";
  const key = JSON.stringify([new Date().toDateString(), scope, text]);
  return {
    suggestion: dismissed.has(key) ? "" : text,
    dismiss: () => setDismissed(previous => new Set(previous).add(key)),
  };
}
