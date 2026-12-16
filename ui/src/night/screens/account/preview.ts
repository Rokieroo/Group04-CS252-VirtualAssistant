import { uiLanguage, type User } from "../../../api";
import type { AdminExercisePointer, CatalogReviewItem } from "../../../api/catalog";
import type { CatalogHealth, CostReport } from "../../../api/types";
import { sampleRequest } from "../../../demo/sampleRequest";
import { previewRoute, previewState } from "../../data/preview";

/**
 * Preview-only answers for Mina, Settings and the staff pages (no backend). Mina's chat and
 * profile changes live in previewState; `?staff=1` makes the sample learner an admin so
 * #catalog and #costs open.
 */
const staff = () => {
  if (typeof location !== "undefined" && new URLSearchParams(location.search).has("staff")) previewState.write("staff", true);
  return previewState.read("staff", false);
};
type Patch = Record<string, unknown>;
const mePatch = () => previewState.read<Patch>("me", {});

async function sampleMe(url: URL): Promise<Patch> {
  const res = await sampleRequest(url.href, { method: "GET" });
  return res.ok ? ((await res.json()) as Patch) : {};
}

previewRoute("GET", /^\/me$/, async ({ url }) => Response.json({ ...(await sampleMe(url)), ...mePatch(), ...(staff() ? { role: "admin" } : {}) }));
previewRoute("PATCH", /^\/me$/, async ({ url, body }) => {
  const patch = { ...mePatch(), ...((body as Patch) ?? {}) };
  previewState.write("me", patch);
  return Response.json({ ...(await sampleMe(url)), ...patch, ...(staff() ? { role: "admin" } : {}) });
});
previewRoute("POST", /^\/me\/confirm-adult$/, () => Response.json({ ok: true }));

// ---- Mina ----
const msgKey = () => "mina.messages." + String(mePatch().companion_mode ?? "buddy");
const VI = /[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]/i;
const EN = /\b(?:i|you|we|my|the|this|that|what|how|hey|hi|hello|yes|no|please|help|explain|study|test|schedule)\b/i;

previewRoute("GET", /^\/ai\/messages$/, () => Response.json(previewState.read(msgKey(), [])));
previewRoute("DELETE", /^\/ai\/messages$/, () => {
  previewState.write(msgKey(), []);
  return new Response(null, { status: 204 });
});
previewRoute("POST", /^\/ai\/chat$/, async ({ url, body }) => {
  const message = String((body as Patch)?.message ?? "");
  const me = { ...(await sampleMe(url)), ...mePatch() };
  const useVi = VI.test(message) || (uiLanguage(me as Pick<User, "account_level" | "language">) === "vi" && !EN.test(message));
  const reply = useVi
    ? "Mình đây! Đây là bản xem trước nên Mina chỉ trả lời mẫu. Khi kết nối app thật, Mina sẽ đọc tiến độ của bạn để gợi ý chặng tiếp theo."
    : "Got it! This is the preview, so I can only give a sample answer. In the connected app I read your live progress and suggest the next stage.";
  const now = new Date().toISOString();
  const list = previewState.read<unknown[]>(msgKey(), []);
  previewState.write(msgKey(), [
    ...list,
    { id: crypto.randomUUID(), role: "user", content: message, created_at: now },
    { id: crypto.randomUUID(), role: "assistant", content: reply, created_at: now },
  ]);
  return Response.json({ reply, provider: "llm", fallback_reason: null, safety_flag: false });
});
previewRoute("GET", /^\/ai\/status$/, () => {
  const used = Math.min(15, previewState.read<unknown[]>(msgKey(), []).length / 2);
  return Response.json({
    mode: mePatch().companion_mode ?? "buddy",
    personality: mePatch().personality ?? "warm",
    girlfriend_access: "hidden",
    girlfriend_mode_allowed: false,
    daily_minutes_used: used,
    daily_limit_minutes: 15,
    daily_limit_reached: false,
    daily_goal_met: false,
    streak_days: 3,
    triggers: [],
    unlocks: {
      unlocked_count: 1,
      total_scenes: 3,
      done_nodes: 4,
      done_milestones: 0,
      next_unlock_nodes_remaining: 2,
      scenes: [
        { id: "cafe", title: "Study café", description: "Finish your first stages", unlocked: true },
        { id: "picnic", title: "Picnic", description: "Complete 6 stages", unlocked: false },
        { id: "cheer", title: "Exam-day cheer", description: "Pass the midterm on time", unlocked: false },
      ],
    },
  });
});

// ---- Staff: catalog ----
// Check names and reason codes as the backend writes them (app/catalog/verification.py).
const check = (name: string, result: string, reason: string) => ({ check: name, result, reason, checked_at: "2026-12-09T06:00:00Z" });
const QUEUE: CatalogReviewItem[] = [
  {
    id: "cat-1",
    title: "Divide and conquer, lecture notes",
    url: "https://www.cs.cmu.edu/~15451/lectures/divide-conquer.pdf",
    provider: "cmu",
    license: "CC-BY-NC-SA-4.0",
    verification_status: "pending",
    checks: [check("domain", "pass", ""), check("fetch", "review", "robots"), check("license", "pass", ""), check("metadata", "pass", "")],
  },
  {
    id: "cat-2",
    title: "Hash tables visualised",
    url: "https://visualgo.net/en/hashtable",
    provider: "visualgo",
    license: null,
    verification_status: "pending",
    checks: [check("domain", "pass", ""), check("fetch", "pass", ""), check("license", "review", "license_unknown"), check("metadata", "pass", "")],
  },
  {
    id: "cat-3",
    title: "Free algorithms ebook (mirror)",
    url: "https://pdf-mirror.example/algorithms.pdf",
    provider: "web",
    license: null,
    verification_status: "pending",
    checks: [check("domain", "fail", "impersonates:mit.edu"), check("fetch", "pass", ""), check("license", "review", "license_unknown"), check("metadata", "pass", "")],
  },
  {
    id: "cat-4",
    title: "MST in 10 minutes",
    url: "https://www.youtube.com/watch?v=mst10",
    provider: "youtube",
    license: "ALL-RIGHTS-RESERVED",
    verification_status: "pending",
    checks: [check("domain", "pass", ""), check("fetch", "pass", ""), check("license", "pass", ""), check("metadata", "review", "uncertain_subjects")],
  },
];
const queue = () => previewState.read<CatalogReviewItem[]>("catalog.queue", QUEUE);
const decided = () => previewState.read<Record<string, number>>("catalog.decided", { verified: 0, rejected: 0 });

previewRoute("GET", /^\/admin\/catalog\/review-queue$/, () => Response.json({ resources: queue() }));
previewRoute("POST", /^\/admin\/catalog\/resources\/([^/:]+):(verify|reject)$/, ({ match, body }) => {
  const id = decodeURIComponent(match[1]);
  const item = queue().find((i) => i.id === id);
  if (!item) return Response.json({ detail: "not_found" }, { status: 404 });
  previewState.write("catalog.queue", queue().filter((i) => i.id !== id));
  const status = match[2] === "verify" ? "verified" : "rejected";
  const d = decided();
  previewState.write("catalog.decided", { ...d, [status]: (d[status] ?? 0) + 1 });
  return Response.json({ id, verification_status: status, license: ((body as Patch)?.license as string) ?? item.license });
});

const POINTERS: AdminExercisePointer[] = [
  {
    id: "ptr-1",
    provider: "openstax",
    title: "Introduction to Computer Science",
    url: "https://openstax.org/books/introduction-computer-science/pages/3-exercises",
    section: "chapter 3, section 3.4",
    exercises: "exercises 3-7",
    license: "CC-BY-4.0",
    no_ai_ingest: true,
    subjects: ["cs.algorithms"],
    license_name: "Creative Commons Attribution 4.0",
    license_url: "https://creativecommons.org/licenses/by/4.0/",
    http_status: 200,
    last_checked_at: "2026-12-09T03:00:00Z",
    alive: true,
  },
];
const pointers = () => previewState.read<AdminExercisePointer[]>("catalog.pointers", POINTERS);
previewRoute("GET", /^\/admin\/catalog\/exercise-pointers$/, () => Response.json(pointers()));
previewRoute("POST", /^\/admin\/catalog\/exercise-pointers$/, ({ body }) => {
  const saved = { ...(body as Patch), id: crypto.randomUUID(), license_name: String((body as Patch)?.license ?? ""), license_url: null, http_status: null, last_checked_at: null, alive: true } as AdminExercisePointer;
  previewState.write("catalog.pointers", [...pointers(), saved]);
  return Response.json(saved);
});
previewRoute("DELETE", /^\/admin\/catalog\/exercise-pointers\/([^/]+)$/, ({ match }) => {
  previewState.write("catalog.pointers", pointers().filter((p) => p.id !== decodeURIComponent(match[1])));
  return new Response(null, { status: 204 });
});

previewRoute("GET", /^\/admin\/catalog\/health$/, ({ url }) => {
  // Like the backend (Query le=30).
  if (Number(url.searchParams.get("days") ?? 7) > 30) return Response.json({ detail: "days must be at most 30" }, { status: 422 });
  const d = decided();
  const health: CatalogHealth = {
    days: Number(url.searchParams.get("days") ?? 7),
    insufficient_nodes: 6,
    gaps: [
      { subject_id: "cs.algorithms", name: "Algorithms", nodes: 4 },
      { subject_id: "cs.graphs", name: "Graph theory", nodes: 2 },
    ],
    resources: { verified: 1284 + (d.verified ?? 0), pending: queue().length, stale: 12, rejected: 213 + (d.rejected ?? 0) },
    connectors: [
      { connector: "openstax", runs: 9, errors: 3, created: 0, last_run_at: "2026-12-10T06:00:00Z", last_error: "timeout after 30 s" },
      { connector: "mit_ocw", runs: 7, errors: 0, created: 14, last_run_at: "2026-12-10T05:30:00Z", last_error: null },
    ],
    dead_links: 1,
    dead: [{ id: "dead-1", title: "Sorting lecture (old link)", url: "https://example.edu/sorting.pdf", http_status: 404, last_checked_at: "2026-12-09T03:00:00Z" }],
    gap_runs: [
      { kind: "fill_gaps", at: "2026-12-10T02:00:00Z", insufficient_before: 9, insufficient_after: 6, ingest_jobs: 5 },
      { kind: "rematch_sources", at: "2026-12-09T02:00:00Z", insufficient_before: 11, insufficient_after: 9, ingest_jobs: 2 },
    ],
  };
  return Response.json(health);
});

// ---- Staff: costs ----
previewRoute("GET", /^\/admin\/costs$/, ({ url }) => {
  const days = Number(url.searchParams.get("days") ?? 7);
  const shown = Math.min(days, 14);
  const daily = Array.from({ length: shown }, (_, i) => {
    const d = new Date(Date.UTC(2026, 11, 10 - (shown - 1 - i)));
    const searches = 40 + ((i * 37) % 55);
    return { day: d.toISOString().slice(0, 10), searches, cost_usd: Math.round(searches * 0.021 * 100) / 100 };
  });
  const searches = daily.reduce((a, d) => a + d.searches, 0);
  const search_cost_usd = Math.round(searches * 0.006 * 100) / 100;
  const llm_cost_usd = Math.round((daily.reduce((a, d) => a + d.cost_usd, 0) - search_cost_usd) * 100) / 100;
  const node = (id: string, title: string, s: number, cost: number) => ({
    node_id: id,
    node_title: title,
    searches: s,
    cache_hits: Math.round(s * 0.6),
    llm_calls: s * 2,
    llm_cost_usd: cost * 0.7,
    search_cost_usd: cost * 0.3,
    cost_usd: cost,
    last_search_at: "2026-12-10T08:00:00Z",
  });
  const report: CostReport = {
    days,
    since: daily[0].day + "T00:00:00Z",
    totals: {
      searches,
      cache_hits: Math.round(searches * 0.63),
      llm_calls: searches * 2,
      llm_calls_today: 118,
      llm_cost_usd,
      search_cost_usd,
      cost_usd: llm_cost_usd + search_cost_usd,
      cost_per_search_usd: (llm_cost_usd + search_cost_usd) / searches,
    },
    nodes: [node("n1", "Merge sort", 64, 1.42), node("n2", "Hash tables", 51, 1.08), node("n3", "Recursion", 38, 0.77), node("n4", "Binary heaps", 22, 0.41)],
    providers: [
      { provider: "web", calls: searches, errors: 3, calls_today: 61, error_rate: 3 / searches, avg_latency_ms: 410, p95_latency_ms: 870, max_latency_ms: 1320, cost_usd: search_cost_usd * 0.7 },
      { provider: "youtube", calls: Math.round(searches * 0.4), errors: 9, calls_today: 22, error_rate: 0.24, avg_latency_ms: 520, p95_latency_ms: 1210, max_latency_ms: 2400, cost_usd: search_cost_usd * 0.3 },
    ],
    daily,
    alerts: [{ provider: "youtube", calls: 25, errors: 6, error_rate: 0.24 }],
  };
  return Response.json(report);
});
