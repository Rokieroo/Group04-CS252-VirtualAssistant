// @vitest-environment jsdom
import { cleanup, screen, within } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, describe, expect, it } from "vitest";
import Costs from "../night/screens/account/Costs";
import { renderNight } from "../night/test/renderNight";
import { costTotals, dailyTotalUsd, type CostReport } from "./costs";

afterEach(cleanup);

const HEALTH = { days: 7, insufficient_nodes: 0, gaps: [], resources: {}, connectors: [], dead_links: 0, dead: [], gap_runs: [] };

describe("costTotals & dailyTotalUsd (Bug 10)", () => {
  it("adds non-search feature AI spend without double-counting search LLM cost already in totals", () => {
    const report: Pick<CostReport, "totals" | "by_feature"> = {
      totals: {
        searches: 2,
        cache_hits: 0,
        llm_calls: 3,
        llm_calls_today: 1,
        llm_cost_usd: 0.75,
        search_cost_usd: 0.5,
        cost_usd: 1.25,
        cost_per_search_usd: 0.625,
      },
      by_feature: [
        { feature: "search", uses: 2, llm_calls: 3, input_tokens: 0, output_tokens: 0, cost_usd: 0.75 },
        { feature: "syllabus_parse", uses: 4, llm_calls: 5, input_tokens: 1200, output_tokens: 400, cost_usd: 0.25 },
        { feature: "companion", uses: 10, llm_calls: 10, input_tokens: 800, output_tokens: 300, cost_usd: 0.1 },
      ],
    };
    const sum = costTotals(report);
    expect(sum.spentUsd).toBeCloseTo(1.6); // 1.25 + 0.25 + 0.10 (NOT + 0.75 again)
    expect(sum.llmCostUsd).toBeCloseTo(1.1); // 0.75 + 0.25 + 0.10
    expect(sum.searchCostUsd).toBeCloseTo(0.5);
    expect(sum.llmCalls).toBe(18); // 3 + 5 + 10
  });

  it("handles days with AI-only spend and days with search+AI spend without double counting", () => {
    // No search LLM cost in window: search API + non-search LLM are disjoint
    expect(dailyTotalUsd({ cost_usd: 0, llm_cost_usd: 0.18 }, { llm_cost_usd: 0 })).toBeCloseTo(0.18);
    expect(dailyTotalUsd({ cost_usd: 0.5, llm_cost_usd: 0.2 }, { llm_cost_usd: 0 })).toBeCloseTo(0.7);
    // Search LLM cost present: d.cost_usd = 0.5 search + 0.75 search_llm = 1.25, d.llm_cost_usd = 0.75 search_llm
    expect(dailyTotalUsd({ cost_usd: 1.25, llm_cost_usd: 0.75 }, { llm_cost_usd: 0.75 })).toBeCloseTo(1.25);
    // Search LLM + extra feature LLM > search cost_usd
    expect(dailyTotalUsd({ cost_usd: 0.75, llm_cost_usd: 1.0 }, { llm_cost_usd: 0.75 })).toBeCloseTo(1.0);
  });

  it("uses backend total_cost_usd directly for mixed search and non-search LLM days (#17)", () => {
    // search_api = 0.50, search_llm = 0.20, other_llm = 0.30
    // => cost_usd = 0.70, llm_cost_usd = 0.50, total_cost_usd = 1.00
    expect(
      dailyTotalUsd(
        { cost_usd: 0.7, llm_cost_usd: 0.5, total_cost_usd: 1.0 },
        { llm_cost_usd: 0.5 },
      ),
    ).toBeCloseTo(1.0);
  });
});

describe("Costs screen (Bug 10)", () => {
  it("includes AI feature cost in Spent, shows AI cost in daily table, and renders the By feature table without double counting", async () => {
    const report: CostReport = {
      days: 7,
      since: "2026-12-13T00:00:00Z",
      totals: {
        searches: 1,
        cache_hits: 0,
        llm_calls: 2,
        llm_calls_today: 0,
        llm_cost_usd: 0.5,
        search_cost_usd: 0.2,
        cost_usd: 0.7,
        cost_per_search_usd: 0.7,
      },
      nodes: [],
      providers: [],
      daily: [
        { day: "2026-12-19", searches: 0, cost_usd: 0, llm_cost_usd: 0.3 },
        { day: "2026-12-20", searches: 1, cost_usd: 0.7, llm_cost_usd: 0.5 },
      ],
      by_feature: [
        { feature: "companion", uses: 6, llm_calls: 6, input_tokens: 500, output_tokens: 200, cost_usd: 0.3 },
        { feature: "search", uses: 1, llm_calls: 2, input_tokens: 0, output_tokens: 0, cost_usd: 0.5 },
      ],
      alerts: [],
    };
    renderNight(createElement(Costs), {
      route: "costs",
      api: (_m, p) => {
        if (p === "/me") return { id: "u1", name: "Admin", account_level: "university", role: "admin" };
        if (p === "/courses") return [];
        if (p === "/admin/costs") return report;
        if (p === "/admin/catalog/health") return HEALTH;
        return undefined;
      },
    });

    // Totals: Spent = $0.70 + $0.30 = $1.00 (AI $0.80 · search $0.20), 8 AI calls (2 search + 6 companion)
    const totals = await screen.findByLabelText("Totals");
    expect(within(totals).getByText("$1.00")).toBeTruthy();
    expect(within(totals).getByText("AI $0.80 · search $0.20")).toBeTruthy();
    expect(within(totals).getByText(/1 searches · 8 AI calls/)).toBeTruthy();

    // Spend per day includes AI-only day ($0.30) and search day ($0.70, not $1.20)
    const dailyCard = screen.getByRole("heading", { name: "Spend per day" }).parentElement!;
    const aiOnlyRow = within(dailyCard).getByText("2026-12-19").closest("tr")!;
    expect(within(aiOnlyRow).getAllByText("$0.30")).toHaveLength(2);
    const searchRow = within(dailyCard).getByText("2026-12-20").closest("tr")!;
    expect(within(searchRow).getByText("$0.50")).toBeTruthy();
    expect(within(searchRow).getByText("$0.70")).toBeTruthy();

    // By feature table shows each feature row
    const featureCard = screen.getByRole("heading", { name: "By feature" }).parentElement!;
    const compRow = within(featureCard).getByText("companion").closest("tr")!;
    expect(within(compRow).getAllByText("6")).toHaveLength(2);
    expect(within(compRow).getByText("$0.30")).toBeTruthy();
    const searchFeatRow = within(featureCard).getByText("search").closest("tr")!;
    expect(within(searchFeatRow).getByText("$0.50")).toBeTruthy();
  });
});
