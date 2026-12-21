import { domainOf } from "../../../api/personalLibrary";
import { ExternalLink } from "../../../components/ExternalLink";
import { useState, type ReactNode } from "react";
import { BackendError } from "../../../api/backend";
import { costTotals, dailyTotalUsd, loadCatalogHealth, loadCosts, type CostReport } from "../../../api/costs";
import type { CatalogHealth } from "../../../api/types";
import { useApp, useT } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { useCrumb } from "../../shell/Shell";
import { Alert, Bar, Button, Card, Chip, Empty, Kicker, Seg, Skeleton } from "../../ui/kit";
import "./account.css";
import "./preview";

const WINDOWS = ["7", "30", "90"] as const;
type Window = (typeof WINDOWS)[number];
export const usd = (v: number) => `$${v.toFixed(v && Math.abs(v) < 0.01 ? 4 : 2)}`;
const pct = (share: number) => `${Math.round(share * 100)}%`;
const num = (v: number) => v.toLocaleString("en-US");
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");

/** Load errors: a 403 means the account is not staff. */
function loadError(e: unknown, fallback: string) {
  if (e instanceof BackendError && e.status === 403) return "Only staff can see this page.";
  return e instanceof Error && e.message ? e.message : fallback;
}

/** The catalog health route accepts at most 30 days (GET /admin/catalog/health, le=30). */
export const HEALTH_MAX_DAYS = 30;

/**
 * Staff pages render (and call /admin/*) only once /me says the account is an admin. The
 * router redirects non-staff too, but only after /me arrives; this keeps admin calls from
 * firing for a learner while the profile loads.
 */
export function StaffOnly({ children }: { children: ReactNode }) {
  const { user } = useApp();
  const t = useT();
  if (!user) return <Skeleton height={240} />;
  if (user.role !== "admin")
    return <Empty title={t("Staff only", "Chỉ dành cho nhân viên")}>{t("Your account can't open this page.", "Tài khoản của bạn không mở được trang này.")}</Empty>;
  return <>{children}</>;
}

/** #costs (staff): spend per day, per roadmap step and per provider, plus catalog health (#419). */
export default function Costs() {
  const t = useT();
  useCrumb([t("Staff", "Nhân viên"), t("Costs", "Chi phí")]);
  return (
    <StaffOnly>
      <CostsPage t={t} />
    </StaffOnly>
  );
}

function CostsPage({ t }: { t: T }) {
  const [days, setDays] = useState<Window>("7");
  const [err, setErr] = useState("");
  const report = useAsync(
    () =>
      loadCosts(Number(days)).catch((e: unknown) => {
        setErr(loadError(e, "Could not load costs."));
        throw e;
      }),
    [days],
  );

  return (
    <div className="acc-costs">
      <div className="head">
        <div>
          <Kicker>{t("Staff only", "Chỉ dành cho nhân viên")}</Kicker>
          <h1 style={{ marginTop: 8 }}>{t("Costs", "Chi phí")}</h1>
          <p className="sub">{t(`What searches and AI calls cost over the last ${days} days.`, `Chi phí tìm kiếm và AI trong ${days} ngày qua.`)}</p>
        </div>
        <Seg label={t("Time window", "Khoảng thời gian")} options={WINDOWS.map((w) => [w, `${w} ${t("days", "ngày")}`] as const)} value={days} onChange={setDays} />
      </div>

      {report.error ? (
        <Alert tone="red" action={<Button sm onClick={() => report.reload()}>{t("Retry", "Thử lại")}</Button>}>
          {err || report.error}
        </Alert>
      ) : !report.data || report.data.days !== Number(days) ? (
        <div className="grid g3">
          <Skeleton height={110} />
          <Skeleton height={110} />
          <Skeleton height={110} />
        </div>
      ) : (
        <CostBody report={report.data} t={t} />
      )}

      <h2 className="acc-h">{t("Catalog health", "Tình trạng kho học liệu")}</h2>
      <HealthPanel days={Math.min(Number(days), HEALTH_MAX_DAYS)} t={t} />
    </div>
  );
}

type T = (en: string, vi: string) => string;

function CostBody({ report, t }: { report: CostReport; t: T }) {
  const { totals } = report;
  const { spentUsd, llmCostUsd, searchCostUsd, llmCalls } = costTotals(report);
  const hit = totals.searches ? totals.cache_hits / totals.searches : 0;
  const dailyRows = report.daily.map((d) => ({ ...d, ai: d.llm_cost_usd ?? 0, total: dailyTotalUsd(d, totals) }));
  const maxDay = Math.max(0, ...dailyRows.map((d) => d.total));
  const features = report.by_feature ?? [];
  const featureTotal = features.reduce((a, f) => a + f.cost_usd, 0);
  const nodeTotal = report.nodes.reduce((a, n) => a + n.cost_usd, 0);
  const providerTotal = report.providers.reduce((a, p) => a + p.cost_usd, 0);
  return (
    <>
      {report.alerts.map((a) => (
        <div key={a.provider} style={{ marginBottom: 12 }}>
          <Alert tone="red">
            <b>{a.provider}</b> {t(`failed ${a.errors} of ${a.calls} calls in the last hour (${pct(a.error_rate)}).`, `lỗi ${a.errors}/${a.calls} lượt trong giờ qua (${pct(a.error_rate)}).`)}
          </Alert>
        </div>
      ))}
      <div className="grid g3" aria-label={t("Totals", "Tổng")}>
        <Card className="stat">
          <span className="kicker">{t("Spent", "Đã chi")}</span>
          <b>{usd(spentUsd)}</b>
          <span className="muted acc-hint">
            {t("AI", "AI")} {usd(llmCostUsd)} · {t("search", "tìm kiếm")} {usd(searchCostUsd)}
          </span>
        </Card>
        <Card className="stat">
          <span className="kicker">{t("Per search", "Mỗi lượt tìm")}</span>
          <b>{usd(totals.cost_per_search_usd)}</b>
          <span className="muted acc-hint">
            {num(totals.searches)} {t("searches", "lượt tìm")} · {num(llmCalls)} {t("AI calls", "lượt AI")}
            {totals.llm_calls_today > 0 ? ` (${num(totals.llm_calls_today)} ${t("today", "hôm nay")})` : ""}
          </span>
        </Card>
        <Card className="stat">
          <span className="kicker">{t("Cache hit rate", "Tỉ lệ dùng bộ nhớ đệm")}</span>
          <b>{pct(hit)}</b>
          <span className="muted acc-hint">{t("Shared source scores", "Điểm nguồn dùng chung")}</span>
        </Card>
      </div>

      <Card className="acc-section acc-table">
        <h2>{t("Spend per day", "Chi phí theo ngày")}</h2>
        {dailyRows.length === 0 ? (
          <Empty title={t("No spend yet", "Chưa có chi phí")} />
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("Day", "Ngày")}</th>
                <th scope="col" className="acc-num">{t("Searches", "Lượt tìm")}</th>
                <th scope="col" className="acc-num">{t("AI cost", "Chi phí AI")}</th>
                <th scope="col" className="acc-num">{t("Cost", "Chi phí")}</th>
                <th scope="col" className="acc-share">{t("Share", "Tỉ lệ")}</th>
              </tr>
            </thead>
            <tbody>
              {dailyRows.map((d) => (
                <tr key={d.day}>
                  <th scope="row" className="mono" style={{ fontWeight: 400 }}>{d.day}</th>
                  <td className="acc-num">{num(d.searches)}</td>
                  <td className="acc-num">{usd(d.ai)}</td>
                  <td className="acc-num">{usd(d.total)}</td>
                  <td className="acc-share">
                    <Bar value={maxDay ? d.total / maxDay : 0} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card className="acc-section acc-table">
        <h2>{t("By feature", "Theo tính năng")}</h2>
        {features.length === 0 ? (
          <Empty title={t("No AI feature usage yet", "Chưa có lượt dùng AI")} />
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("Feature", "Tính năng")}</th>
                <th scope="col" className="acc-num">{t("Uses", "Lượt dùng")}</th>
                <th scope="col" className="acc-num">{t("AI calls", "Lượt AI")}</th>
                <th scope="col" className="acc-num">{t("Cost", "Chi phí")}</th>
                <th scope="col" className="acc-share">{t("Share", "Tỉ lệ")}</th>
              </tr>
            </thead>
            <tbody>
              {features.map((f) => (
                <tr key={f.feature}>
                  <th scope="row" style={{ fontWeight: 400 }}>{f.feature}</th>
                  <td className="acc-num">{num(f.uses)}</td>
                  <td className="acc-num">{num(f.llm_calls)}</td>
                  <td className="acc-num">{usd(f.cost_usd)}</td>
                  <td className="acc-share">
                    <Bar value={featureTotal ? f.cost_usd / featureTotal : 0} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card className="acc-section acc-table">
        {/* The API attributes spend to source searches only, per roadmap step; LLM spend of other
            features (syllabus parsing, Ask, Mina) is not recorded yet (#433). */}
        <h2>{t("Per roadmap step", "Theo chặng học")}</h2>
        {report.nodes.length === 0 ? (
          <Empty title={t("No searches yet", "Chưa có lượt tìm")} />
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("Step", "Chặng")}</th>
                <th scope="col" className="acc-num">{t("Searches", "Lượt tìm")}</th>
                <th scope="col" className="acc-num">{t("From cache", "Từ bộ nhớ đệm")}</th>
                <th scope="col" className="acc-num">{t("AI calls", "Lượt AI")}</th>
                <th scope="col" className="acc-num">{t("AI cost", "Chi phí AI")}</th>
                <th scope="col" className="acc-num">{t("Total", "Tổng")}</th>
                <th scope="col" className="acc-share">{t("Share", "Tỉ lệ")}</th>
              </tr>
            </thead>
            <tbody>
              {report.nodes.map((n, i) => (
                <tr key={n.node_id ?? `deleted-${i}`}>
                  <th scope="row" style={{ fontWeight: 400 }}>
                    <span className="wiki">{n.node_title}</span>
                  </th>
                  <td className="acc-num">{num(n.searches)}</td>
                  <td className="acc-num">{num(n.cache_hits)}</td>
                  <td className="acc-num">{num(n.llm_calls)}</td>
                  <td className="acc-num">{usd(n.llm_cost_usd)}</td>
                  <td className="acc-num">{usd(n.cost_usd)}</td>
                  <td className="acc-share">
                    <Bar value={nodeTotal ? n.cost_usd / nodeTotal : 0} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card className="acc-section acc-table">
        <h2>{t("Per provider", "Theo nhà cung cấp")}</h2>
        {report.providers.length === 0 ? (
          <Empty title={t("No provider calls yet", "Chưa có lượt gọi")} />
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("Provider", "Nhà cung cấp")}</th>
                <th scope="col" className="acc-num">{t("Calls", "Lượt gọi")}</th>
                <th scope="col" className="acc-num">{t("Today", "Hôm nay")}</th>
                <th scope="col" className="acc-num">{t("Errors", "Lỗi")}</th>
                <th scope="col" className="acc-num">p95</th>
                <th scope="col" className="acc-num">{t("Cost", "Chi phí")}</th>
                <th scope="col" className="acc-share">{t("Share", "Tỉ lệ")}</th>
              </tr>
            </thead>
            <tbody>
              {report.providers.map((p) => (
                <tr key={p.provider}>
                  <th scope="row" style={{ fontWeight: 400 }}>{p.provider}</th>
                  <td className="acc-num">{num(p.calls)}</td>
                  <td className="acc-num">{num(p.calls_today)}</td>
                  <td className="acc-num">
                    {num(p.errors)} <span className={p.error_rate > 0.2 ? "" : "faint"} style={p.error_rate > 0.2 ? { color: "var(--red)" } : undefined}>({pct(p.error_rate)})</span>
                  </td>
                  <td className="acc-num">{num(p.p95_latency_ms)} ms</td>
                  <td className="acc-num">{usd(p.cost_usd)}</td>
                  <td className="acc-share">
                    <Bar value={providerTotal ? p.cost_usd / providerTotal : 0} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

/** Where the shared catalog lacks sources (classic CatalogHealthPanel). */
export function HealthPanel({ days, t }: { days: number; t: T }) {
  const [err, setErr] = useState("");
  const health = useAsync<CatalogHealth>(
    () =>
      loadCatalogHealth(days).catch((e: unknown) => {
        setErr(loadError(e, "Could not load catalog health."));
        throw e;
      }),
    [days],
  );
  if (health.error)
    return (
      <Alert tone="red" action={<Button sm onClick={() => health.reload()}>{t("Retry", "Thử lại")}</Button>}>
        {err || health.error}
      </Alert>
    );
  const h = health.data;
  if (!h || h.days !== days) return <Skeleton height={160} />;
  const res = h.resources;
  return (
    <div className="stack">
      <div className="row acc-totals" aria-label={t("Catalog totals", "Tổng kho học liệu")}>
        <Chip tone="teal">{num(res.verified ?? 0)} {t("verified", "đã duyệt")}</Chip>
        <Chip>{num(res.pending ?? 0)} {t("waiting", "đang chờ")}</Chip>
        <Chip tone="amber">{num(res.stale ?? 0)} {t("stale", "cũ")}</Chip>
        <Chip>{num(res.rejected ?? 0)} {t("rejected", "bị loại")}</Chip>
        <Chip tone={h.insufficient_nodes ? "amber" : "teal"}>{h.insufficient_nodes} {t("steps short of sources", "chặng thiếu nguồn")}</Chip>
        <Chip tone={h.dead_links ? "red" : undefined}>{h.dead_links} {t("dead links", "liên kết hỏng")}</Chip>
      </div>
      <div className="grid g2">
        <Card className="acc-table">
          <h2>{t("Missing sources by subject", "Thiếu nguồn theo môn")}</h2>
          {h.gaps.length === 0 ? (
            <Empty title={t("Every step has sources", "Chặng nào cũng có nguồn")} />
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("Subject", "Môn")}</th>
                  <th scope="col" className="acc-num">{t("Steps", "Chặng")}</th>
                </tr>
              </thead>
              <tbody>
                {h.gaps.map((g) => (
                  <tr key={g.subject_id}>
                    <th scope="row" style={{ fontWeight: 400 }}>{g.name}</th>
                    <td className="acc-num">{g.nodes}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card className="acc-table">
          <h2>{t(`Connectors (last ${h.days} days)`, `Bộ kết nối (${h.days} ngày qua)`)}</h2>
          {h.connectors.length === 0 ? (
            <Empty title={t("No connector runs", "Chưa có lượt chạy")} />
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("Connector", "Bộ kết nối")}</th>
                  <th scope="col" className="acc-num">{t("Runs", "Lượt")}</th>
                  <th scope="col" className="acc-num">{t("New", "Mới")}</th>
                  <th scope="col" className="acc-num">{t("Errors", "Lỗi")}</th>
                  <th scope="col">{t("Last run", "Lần chạy cuối")}</th>
                </tr>
              </thead>
              <tbody>
                {h.connectors.map((c) => (
                  <tr key={c.connector}>
                    <th scope="row" style={{ fontWeight: 400 }}>
                      {c.connector}
                      {c.last_error && <div className="faint acc-hint">{c.last_error}</div>}
                    </th>
                    <td className="acc-num">{c.runs}</td>
                    <td className="acc-num">{c.created}</td>
                    <td className="acc-num" style={c.errors ? { color: "var(--red)" } : undefined}>{c.errors}</td>
                    <td className="faint acc-hint">{when(c.last_run_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
      {h.gap_runs.length > 0 && (
        <Card className="acc-table">
          <h2>{t("Gap runs", "Lượt bổ sung nguồn")}</h2>
          <table>
            <thead>
              <tr>
                <th scope="col">{t("When", "Lúc")}</th>
                <th scope="col">{t("Run", "Loại")}</th>
                <th scope="col" className="acc-num">{t("Steps short, before → after", "Chặng thiếu, trước → sau")}</th>
                <th scope="col" className="acc-num">{t("Ingests queued", "Lượt nạp")}</th>
              </tr>
            </thead>
            <tbody>
              {h.gap_runs.map((r) => (
                <tr key={r.kind + r.at}>
                  <th scope="row" style={{ fontWeight: 400 }}>{when(r.at)}</th>
                  <td>{r.kind === "fill_gaps" ? t("Fill gaps", "Bổ sung nguồn") : t("Rematch sources", "Ghép lại nguồn")}</td>
                  <td className="acc-num">
                    {r.insufficient_before} → {r.insufficient_after}
                  </td>
                  <td className="acc-num">{r.ingest_jobs}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      {h.dead.length > 0 && (
        <Card className="acc-table">
          <h2>{t("Dead links", "Liên kết hỏng")}</h2>
          <table>
            <tbody>
              {h.dead.map((d) => (
                <tr key={d.id}>
                  <th scope="row" style={{ fontWeight: 400 }}>
                    <ExternalLink className="acc-title" href={d.url}>
                      {d.title}
                    </ExternalLink>
                    <div className="domain">{domainOf(d.url) || d.url}</div>
                  </th>
                  <td className="acc-num">{d.http_status ?? "—"}</td>
                  <td className="faint acc-hint">{when(d.last_checked_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
