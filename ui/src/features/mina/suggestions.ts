import { useEffect, useState } from "react";
import { call } from "../../api/backend";
import type { CourseInsightsOut } from "../../api/pathlyV1Mock";

export function reviewPrompt(insight: CourseInsightsOut, courseId: string) {
  const score = insight.last_test_score_pct;
  if (insight.course_id !== courseId) return "";
  if (typeof score === "number" && score >= 0 && score < 70)
    return "I scored " + score + "% on my last test. Help me review the parts I missed.";
  return insight.tone === "nudge" && insight.message_vi ? insight.message_vi : "";
}

// Optional enrichment. A missing insights endpoint must never block chat.
export function useStudySuggestion(courseId?: string, enabled = true) {
  const [result, setResult] = useState<{ courseId?: string; text: string }>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    async function load() {
      if (courseId) {
        const insight = await call<CourseInsightsOut>("/courses/" + encodeURIComponent(courseId) + "/insights");
        return reviewPrompt(insight, courseId);
      }
      const plan = await call<{ items: { title: string }[] }>("/today");
      const title = plan.items?.[0]?.title;
      return title ? "Help me plan today's study session for " + title + "." : "";
    }
    void load().then(text => {
      if (active) setResult({ courseId, text });
    }).catch(() => { if (active) setResult(undefined); });
    return () => { active = false; };
  }, [courseId, enabled]);
  return result?.courseId === courseId ? result?.text : undefined;
}
