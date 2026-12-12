/**
 * Insights charts. Plain HTML marks: thin bars with a 2px surface gap, one shared tooltip on
 * hover and keyboard focus (value first, then label), a legend for multi-series charts and a
 * screen-reader table carrying every value, so nothing depends on colour or hovering alone.
 */
import { useRef, useState, type FocusEvent, type PointerEvent, type ReactNode } from "react";
import { useL } from "../plan/common";
import { MIX_ORDER, type StatusMix } from "./grades";

const pct = (x: number) => `${Math.round(x * 100)}%`;

type TipState = { x: number; y: number; value: string; label: string } | null;

/** One tooltip per chart, positioned inside the chart box from the mark's rect or the pointer. */
function useTip() {
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<TipState>(null);
  const at = (value: string, label: string) => ({
    onPointerMove: (e: PointerEvent<HTMLElement>) => {
      const r = box.current?.getBoundingClientRect();
      if (r) setTip({ x: e.clientX - r.left, y: e.clientY - r.top, value, label });
    },
    onFocus: (e: FocusEvent<HTMLElement>) => {
      const r = box.current?.getBoundingClientRect();
      const m = e.currentTarget.getBoundingClientRect();
      if (r) setTip({ x: m.left + m.width / 2 - r.left, y: m.top - r.top, value, label });
    },
    onPointerLeave: () => setTip(null),
    onBlur: () => setTip(null),
    tabIndex: 0,
    "aria-label": `${label}: ${value}`,
  });
  const el = tip && (
    <div className="in-tip" role="presentation" style={{ left: tip.x, top: tip.y }}>
      <b>{tip.value}</b>
      <span>{tip.label}</span>
    </div>
  );
  return { box, at, el };
}

function ChartCard({ title, sub, legend, children, table }: { title: string; sub?: string; legend?: ReactNode; children: ReactNode; table: ReactNode }) {
  return (
    <section className="card in-chart" aria-label={title}>
      <div className="row between in-chart-head">
        <div>
          <h3>{title}</h3>
          {sub && <p className="faint in-chart-sub">{sub}</p>}
        </div>
        {legend}
      </div>
      {children}
      <table className="sr">{table}</table>
    </section>
  );
}

// ------------------------------------------------------------------ status mix (100% stacked)

export function StatusMixChart({ rows, title }: { rows: { id: string; name: string; mix: StatusMix }[]; title?: string }) {
  const L = useL();
  const { box, at, el } = useTip();
  const name: Record<(typeof MIX_ORDER)[number], string> = {
    done: L("Done", "Đã xong"),
    review: L("Needs review", "Cần ôn"),
    progress: L("In progress", "Đang học"),
    available: L("Available", "Có thể học"),
    locked: L("Locked", "Đang khoá"),
  };
  const totals = MIX_ORDER.map((k) => rows.reduce((n, r) => n + r.mix[k], 0));
  return (
    <ChartCard
      title={title ?? L("Where each course stands", "Tình trạng từng môn")}
      sub={title ? undefined : L("Stages by status", "Số chặng theo trạng thái")}
      legend={
        <div className="legend in-legend">
          {MIX_ORDER.map((k, i) => (
            <span key={k} className={`in-key in-st-${k}`}>
              <i className="in-sw" />
              {name[k]} <span className="faint">{totals[i]}</span>
            </span>
          ))}
        </div>
      }
      table={
        <>
          <thead>
            <tr>
              <th>{L("Course", "Môn học")}</th>
              {MIX_ORDER.map((k) => (
                <th key={k}>{name[k]}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.name}</td>
                {MIX_ORDER.map((k) => (
                  <td key={k}>{r.mix[k]}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </>
      }
    >
      <div className="in-plot" ref={box}>
        {rows.map((r, ri) => {
          const total = MIX_ORDER.reduce((n, k) => n + r.mix[k], 0);
          return (
            <div className="in-hrow" key={r.id} style={{ ["--i" as string]: ri }}>
              <span className="in-hlabel">{r.name}</span>
              <div className="in-stack">
                {MIX_ORDER.filter((k) => r.mix[k] > 0).map((k) => (
                  <span
                    key={k}
                    className={`in-seg in-st-${k}`}
                    style={{ flexGrow: r.mix[k] }}
                    {...at(L(`${r.mix[k]} of ${total} stages`, `${r.mix[k]}/${total} chặng`), `${r.name} · ${name[k]}`)}
                  />
                ))}
              </div>
              <span className="faint mono in-hval">{total}</span>
            </div>
          );
        })}
        {el}
      </div>
    </ChartCard>
  );
}

// ------------------------------------------------------------------ mastery bar + grade tick

export function MasteryGradeChart({ rows }: { rows: { id: string; name: string; mastery: number; grade: number | null }[] }) {
  const L = useL();
  const { box, at, el } = useTip();
  return (
    <ChartCard
      title={L("Mastery and estimated grade", "Thành thạo và điểm dự kiến")}
      sub={L("Per course, 0–100%", "Theo môn, 0–100%")}
      legend={
        <div className="legend in-legend">
          <span className="in-key">
            <i className="in-sw in-sw-mastery" />
            {L("Mastery", "Thành thạo")}
          </span>
          <span className="in-key">
            <i className="in-sw in-sw-tick" />
            {L("Estimated grade", "Điểm dự kiến")}
          </span>
        </div>
      }
      table={
        <>
          <thead>
            <tr>
              <th>{L("Course", "Môn học")}</th>
              <th>{L("Mastery", "Thành thạo")}</th>
              <th>{L("Estimated grade", "Điểm dự kiến")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.name}</td>
                <td>{pct(r.mastery)}</td>
                <td>{r.grade != null ? pct(r.grade) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </>
      }
    >
      <div className="in-plot" ref={box}>
        {rows.map((r, ri) => (
          <div className="in-hrow" key={r.id} style={{ ["--i" as string]: ri }}>
            <span className="in-hlabel">{r.name}</span>
            <div className="in-track">
              <span className="in-bar" style={{ width: pct(r.mastery) }} {...at(pct(r.mastery), `${r.name} · ${L("Mastery", "Thành thạo")}`)} />
              {r.grade != null && (
                <span className="in-tick" style={{ left: pct(r.grade) }} {...at(pct(r.grade), `${r.name} · ${L("Estimated grade", "Điểm dự kiến")}`)} />
              )}
            </div>
            <span className="mono in-hval">{r.grade != null ? pct(r.grade) : pct(r.mastery)}</span>
          </div>
        ))}
        {el}
      </div>
    </ChartCard>
  );
}

// ------------------------------------------------------------------ mastery by week (columns)

export function WeekMasteryChart({
  weeks,
  exams,
}: {
  weeks: { week: number; mastery: number; stages: number }[];
  exams: { id: string; title: string; week: number | null; weight: number }[];
}) {
  const L = useL();
  const { box, at, el } = useTip();
  if (!weeks.length) return null;
  const examAt = new Map<number, typeof exams>();
  exams.forEach((e) => e.week != null && examAt.set(e.week, [...(examAt.get(e.week) ?? []), e]));
  return (
    <ChartCard
      title={L("Mastery by week", "Thành thạo theo tuần")}
      sub={L("Average mastery of each week's stages · ◆ assessment", "Thành thạo trung bình của các chặng mỗi tuần · ◆ bài đánh giá")}
      table={
        <>
          <thead>
            <tr>
              <th>{L("Week", "Tuần")}</th>
              <th>{L("Mastery", "Thành thạo")}</th>
              <th>{L("Stages", "Chặng")}</th>
              <th>{L("Assessments", "Bài đánh giá")}</th>
            </tr>
          </thead>
          <tbody>
            {weeks.map((w) => (
              <tr key={w.week}>
                <td>{w.week}</td>
                <td>{pct(w.mastery)}</td>
                <td>{w.stages}</td>
                <td>{(examAt.get(w.week) ?? []).map((e) => e.title).join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </>
      }
    >
      <div className="in-plot in-cols-wrap" ref={box}>
        <div className="in-ygrid" aria-hidden="true">
          <span style={{ bottom: "100%" }}>100%</span>
          <span style={{ bottom: "50%" }}>50%</span>
          <span style={{ bottom: "0%" }}>0</span>
        </div>
        <div className="in-cols">
          {weeks.map((w, i) => {
            const ex = examAt.get(w.week);
            return (
              <div className="in-col" key={w.week} style={{ ["--i" as string]: i }}>
                <div className="in-col-plot">
                  {ex && (
                    <span
                      className="in-exam"
                      {...at(ex.map((e) => `${e.title}${e.weight ? ` · ${e.weight}%` : ""}`).join(", "), L(`Week ${w.week} assessment`, `Bài đánh giá tuần ${w.week}`))}
                    />
                  )}
                  <span
                    className="in-colbar"
                    style={{ height: `max(${pct(w.mastery)}, 3px)` }}
                    {...at(pct(w.mastery), L(`Week ${w.week} · ${w.stages} stage${w.stages === 1 ? "" : "s"}`, `Tuần ${w.week} · ${w.stages} chặng`))}
                  />
                </div>
                <span className="faint mono in-col-label">{L(`W${w.week}`, `T${w.week}`)}</span>
              </div>
            );
          })}
        </div>
        {el}
      </div>
    </ChartCard>
  );
}
