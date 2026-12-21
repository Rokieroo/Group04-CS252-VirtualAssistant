import { useEffect, useId, useRef, useState } from "react";
import type { CompanionAction, Language } from "../../api";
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
  onApply: (action: CompanionAction) => Promise<void>;
}) {
  const titleId = useId();
  const [status, setStatus] = useState<ActionCardStatus>("pending");
  const [error, setError] = useState("");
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
      await onApply(action);
      if (mountedRef.current) {
        setStatus("applied");
      }
    } catch (caught) {
      if (mountedRef.current) {
        setError(caught instanceof Error && caught.message ? caught.message : copy.failed);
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
            <dd
              className="mina-action-card-values"
              aria-label={copy.fromTo(diff.before, diff.after)}
            >
              <span className="mina-action-card-before">{diff.before}</span>
              <span className="mina-action-card-arrow" aria-hidden="true">
                →
              </span>
              <span className="mina-action-card-after">{diff.after}</span>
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
          {copy.applied}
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
