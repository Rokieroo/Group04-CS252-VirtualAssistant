import { useEffect, useId, useRef, useState } from "react";
import type { CompanionAction, Language } from "../../api";
import type { ApplyActionResult } from "./applyAction";
import "./MinaActionCard.css";

export type ActionCardStatus = "pending" | "applying" | "applied" | "cancelled" | "error";

const COPY = {
  en: {
    apply: "Apply",
    applying: "Applying…",
    applied: "Applied",
    cancel: "Cancel",
    cancelled: "Cancelled",
    retry: "Retry",
    failed: "Could not apply this change. Please try again.",
    over_daily_limit: "Not saved: your daily limit cannot hold that many hours a week. Raise the daily limit or lower the weekly hours first.",
    no_availability: "No session was planned: you have no free time this week. Add some in Schedule, or tell me when you are free.",
    nothing_due: "No session was planned: there is nothing left to schedule in this period.",
    fromTo: (before: string, after: string) => `${before} to ${after}`,
  },
  vi: {
    apply: "Áp dụng",
    applying: "Đang áp dụng…",
    applied: "Đã áp dụng",
    cancel: "Hủy",
    cancelled: "Đã hủy",
    retry: "Thử lại",
    failed: "Không thể áp dụng thay đổi này. Vui lòng thử lại.",
    over_daily_limit: "Chưa lưu: giới hạn mỗi ngày không đủ cho số giờ mỗi tuần đó. Hãy tăng giới hạn mỗi ngày hoặc giảm số giờ mỗi tuần trước nhé.",
    no_availability: "Chưa xếp được buổi nào vì bạn chưa có giờ rảnh trong khoảng này. Hãy thêm giờ rảnh ở Lịch học, hoặc nhắn mình biết khi nào bạn rảnh.",
    nothing_due: "Chưa xếp buổi nào vì không còn phần học nào cần xếp trong khoảng này.",
    fromTo: (before: string, after: string) => `từ ${before} thành ${after}`,
  },
} as const;

export function MinaActionCard({
  action,
  language = "en",
  onApply,
}: {
  action: CompanionAction;
  language?: Language;
  onApply: (action: CompanionAction) => Promise<ApplyActionResult | void>;
}) {
  const titleId = useId();
  const [status, setStatus] = useState<ActionCardStatus>("pending");
  const [error, setError] = useState("");
  const [nothingPlanned, setNothingPlanned] = useState<ApplyActionResult["nothingPlanned"]>();
  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  const copy = COPY[language];

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  async function handleApply() {
    if (
      inFlightRef.current ||
      status === "applying" ||
      status === "applied" ||
      status === "cancelled"
    ) {
      return;
    }
    inFlightRef.current = true;
    setStatus("applying");
    setError("");
    try {
      const result = await onApply(action);
      if (mountedRef.current) {
        setNothingPlanned(result?.nothingPlanned);
        setStatus("applied");
      }
    } catch (caught) {
      if (mountedRef.current) {
        const message = caught instanceof Error ? caught.message : "";
        setError(message === "weekly_hours_over_daily_limit" ? copy.over_daily_limit : message || copy.failed);
        setStatus("error");
      }
    } finally {
      inFlightRef.current = false;
    }
  }

  function handleCancel() {
    if (inFlightRef.current || status === "applying" || status === "applied") {
      return;
    }
    setError("");
    setStatus("cancelled");
  }

  return (
    <section
      className="mina-action-card"
      data-status={status}
      aria-labelledby={titleId}
    >
      <header className="mina-action-card-header">
        <h4 id={titleId} className="mina-action-card-title">
          {action.title}
        </h4>
      </header>

      <dl className="mina-action-card-diffs">
        {action.changes.map((diff, index) => (
          <div key={`${diff.label}-${index}`} className="mina-action-card-diff">
            <dt className="mina-action-card-label">{diff.label}</dt>
            <dd className="mina-action-card-values">
              <span className="sr-only">{copy.fromTo(diff.before, diff.after)}</span>
              <span className="mina-action-card-before" aria-hidden="true">{diff.before}</span>
              <span className="mina-action-card-arrow" aria-hidden="true">
                →
              </span>
              <span className="mina-action-card-after" aria-hidden="true">{diff.after}</span>
            </dd>
          </div>
        ))}
      </dl>

      {status === "error" && (
        <p role="alert" className="mina-action-card-error">
          {error}
        </p>
      )}

      {status === "applied" && (
        <p role="status" className="mina-action-card-status applied">
          {nothingPlanned ? copy[nothingPlanned] : copy.applied}
        </p>
      )}

      {status === "cancelled" && (
        <p role="status" className="mina-action-card-status cancelled">
          {copy.cancelled}
        </p>
      )}

      {(status === "pending" || status === "applying" || status === "error") && (
        <div className="mina-action-card-controls">
          <button
            type="button"
            className="button primary mina-action-card-apply"
            disabled={status === "applying"}
            aria-busy={status === "applying"}
            onClick={() => void handleApply()}
          >
            {status === "applying"
              ? copy.applying
              : status === "error"
                ? copy.retry
                : copy.apply}
          </button>
          <button
            type="button"
            className="button mina-action-card-cancel"
            disabled={status === "applying"}
            onClick={handleCancel}
          >
            {copy.cancel}
          </button>
        </div>
      )}
    </section>
  );
}
