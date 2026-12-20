import { useId, useRef } from "react";
import { normalizeDate } from "../api/syllabus";

/**
 * Normalize a manually typed date (YYYY-MM-DD or DD/MM/YYYY) into ISO YYYY-MM-DD
 * when it is a valid calendar date; keep raw trimmed text otherwise so the user
 * can see and fix typos without losing input.
 */
export function normalizeDateInput(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  return normalizeDate(trimmed) || trimmed;
}

export interface DateFieldProps {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  className?: string;
  ariaLabel?: string;
  pickerLabel?: string;
  placeholder?: string;
  disabled?: boolean;
}

/**
 * Editable date input that allows free typing (YYYY-MM-DD or DD/MM/YYYY) without
 * React resetting partial keystrokes, while keeping an accessible calendar picker.
 * Always associate an external <label htmlFor={id}> with the text input rather
 * than wrapping DateField inside <label>.
 */
export function DateField({
  id,
  value,
  onChange,
  className,
  ariaLabel,
  pickerLabel,
  placeholder = "YYYY-MM-DD",
  disabled,
}: DateFieldProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const pickerRef = useRef<HTMLInputElement>(null);
  const pickerValue = normalizeDate(value);
  const buttonLabel =
    pickerLabel || (ariaLabel ? `Pick date for ${ariaLabel}` : "Pick date");

  const openPicker = () => {
    const el = pickerRef.current;
    if (!el || el.disabled) return;
    if (typeof el.showPicker === "function") {
      try {
        el.showPicker();
        return;
      } catch {
        // Fallback for browsers that restrict showPicker()
      }
    }
    el.click();
  };

  return (
    <span
      style={{
        position: "relative",
        display: "inline-flex",
        alignItems: "center",
        width: "100%",
      }}
    >
      <input
        id={inputId}
        type="text"
        inputMode="numeric"
        className={className}
        aria-label={ariaLabel}
        placeholder={placeholder}
        disabled={disabled}
        value={value}
        style={{ width: "100%", paddingRight: "30px" }}
        onChange={(e) => onChange(e.target.value)}
        onBlur={(e) => {
          const normalized = normalizeDateInput(e.target.value);
          if (normalized !== e.target.value) onChange(normalized);
        }}
      />
      <input
        ref={pickerRef}
        type="date"
        aria-hidden="true"
        tabIndex={-1}
        disabled={disabled}
        value={pickerValue}
        onChange={(e) => onChange(e.target.value)}
        style={{
          position: "absolute",
          right: "2px",
          width: "22px",
          height: "22px",
          opacity: 0,
          pointerEvents: "none",
        }}
      />
      <button
        type="button"
        disabled={disabled}
        onClick={openPicker}
        aria-label={buttonLabel}
        title={buttonLabel}
        style={{
          position: "absolute",
          right: "4px",
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          minHeight: 0,
          minWidth: 0,
          width: "24px",
          height: "24px",
          background: "transparent",
          border: 0,
          padding: "2px",
          cursor: "pointer",
          color: "inherit",
          opacity: 0.75,
          lineHeight: 1,
        }}
      >
        <svg
          aria-hidden="true"
          focusable="false"
          width="15"
          height="15"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <rect x="2" y="3" width="12" height="11" rx="2" />
          <path d="M5 1.75V4M11 1.75V4M2 6.5h12" />
        </svg>
      </button>
    </span>
  );
}
