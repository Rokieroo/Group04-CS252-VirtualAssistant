import { call } from "./backend";
import type { CatalogHealth, CostReport as BaseCostReport } from "./types";

export type FeatureCost = {
  feature: string;
  uses: number;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
};

export type DailyCost = {
  day: string;
  searches: number;
  cost_usd: number;
  llm_cost_usd?: number;
  total_cost_usd?: number;
};

export type CostReport = Omit<BaseCostReport, "daily" | "by_feature"> & {
  daily: DailyCost[];
  by_feature?: FeatureCost[];
};

/**
 * Combined spend and AI call totals across search and non-search features.
 * Backend `totals` already includes search LLM spend (`by_feature` row `feature === "search"`),
 * so only non-search feature rows are added on top to avoid double counting.
 */
export function costTotals(report: Pick<CostReport, "totals" | "by_feature">) {
  const extra = (report.by_feature ?? []).filter((f) => f.feature !== "search");
  const extraAiCost = extra.reduce((sum, f) => sum + f.cost_usd, 0);
  const extraAiCalls = extra.reduce((sum, f) => sum + f.llm_calls, 0);
  return {
    spentUsd: report.totals.cost_usd + extraAiCost,
    llmCostUsd: report.totals.llm_cost_usd + extraAiCost,
    searchCostUsd: report.totals.search_cost_usd,
    llmCalls: report.totals.llm_calls + extraAiCalls,
  };
}

/**
 * One day's total cost without double-counting search LLM spend.
 * In backend `costs.py`, `d.cost_usd = search_api + search_llm` while `d.llm_cost_usd = search_llm + other_llm`.
 */
export function dailyTotalUsd(
  d: Pick<DailyCost, "cost_usd" | "llm_cost_usd" | "total_cost_usd">,
  totals: Pick<CostReport["totals"], "llm_cost_usd">,
): number {
  if (typeof d.total_cost_usd === "number") return d.total_cost_usd;
  const llm = d.llm_cost_usd ?? 0;
  if (totals.llm_cost_usd === 0) return d.cost_usd + llm;
  return Math.max(d.cost_usd, llm);
}

/** Spend over the last ``days``; the backend answers 403 unless the user is an admin. */
export const loadCosts = (days = 7) => call<CostReport>(`/admin/costs?days=${days}`);

/** Catalog gaps, connector failures and dead links (#105); admins only, like costs. */
export const loadCatalogHealth = (days = 7) =>
  call<CatalogHealth>(`/admin/catalog/health?days=${days}`);
