import { useRef } from "react";

const ISO_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DMY_RE = /^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$/;

/** Normalize a manually typed date (YYYY-MM-DD or DD/MM/YYYY) into ISO YYYY-MM-DD. */
export function normalizeDateInput(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  if (ISO_RE.test(trimmed)) return trimmed;
  const dmy = DMY_RE.exec(trimmed);
  if (dmy) {
    const [, day, month, year] = dmy;
    return `${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
  }
  return trimmed;
}

interface DateFieldProps {
  value: string;
  onChange: (value: string) => void;
  className?: string;
  ariaLabel?: string;
  placeholder?: string;
}

/**
 * Editable date input that allows free typing (YYYY-MM-DD or DD/MM/YYYY) without
 * React resetting partial keystrokes, while keeping a clickable calendar picker.
 */
export function DateField({
  value,
  onChange,
  className,
  ariaLabel,
  placeholder = "YYYY-MM-DD",
}: DateFieldProps) {
  const pickerRef = useRef<HTMLInputElement>(null);
  const pickerValue = ISO_RE.test(value) ? value : "";

  const openPicker = () => {
    const el = pickerRef.current;
    if (!el) return;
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
    <span style={{ position: "relative", display: "inline-flex", alignItems: "center", width: "100%" }}>
      <input
        type="text"
        inputMode="numeric"
        className={className}
        aria-label={ariaLabel}
        placeholder={placeholder}
        value={value}
        style={{ width: "100%", paddingRight: "28px" }}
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
        aria-hidden="true"
        tabIndex={-1}
        onClick={openPicker}
        title="Pick date"
        style={{
          position: "absolute",
          right: "4px",
          background: "transparent",
          border: 0,
          padding: "2px",
          cursor: "pointer",
          color: "inherit",
          opacity: 0.7,
          lineHeight: 1,
          fontSize: "13px",
        }}
      >
        📅
      </button>
    </span>
  );
}
