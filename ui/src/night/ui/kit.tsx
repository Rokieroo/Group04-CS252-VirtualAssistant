/**
 * Night UI kit: small React wrappers over the theme classes in night.css. Prefer these to raw
 * class names so the look stays consistent; a screen may still use theme classes directly
 * (row, stack, grid g2, card tight, kicker, muted, faint, wiki, chip…).
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import type { ThemeMode } from "../theme/presets";

type BtnVariant = "primary" | "ghost" | "danger" | undefined;
export function Button({
  variant,
  sm,
  href,
  className = "",
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; sm?: boolean; href?: string }) {
  const cls = ["btn", variant, sm ? "sm" : "", className].filter(Boolean).join(" ");
  if (href)
    return (
      <a className={cls} href={rest.disabled ? undefined : href} aria-disabled={rest.disabled || undefined}>
        {children}
      </a>
    );
  return (
    <button type="button" className={cls} {...rest}>
      {children}
    </button>
  );
}

export function IconButton({ label, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button type="button" className="icon-btn" aria-label={label} title={label} {...rest}>
      {children}
    </button>
  );
}

export type Tone = "teal" | "amber" | "red" | "mint" | "lav" | "cite" | "nosrc" | undefined;
export function Chip({ tone, children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span className={`chip${tone ? " " + tone : ""}`} title={title}>
      {children}
    </span>
  );
}
/** A citation chip, e.g. <Cite>Syllabus p.4</Cite>. */
export const Cite = ({ children }: { children: ReactNode }) => <Chip tone="cite">{children}</Chip>;

export const Kicker = ({ children }: { children: ReactNode }) => <div className="kicker">{children}</div>;
/** A stage/concept name rendered as [[wikilink]]. */
export const Wiki = ({ children }: { children: ReactNode }) => <span className="wiki">{children}</span>;

export function Head({ title, sub, actions }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="head">
      <div>
        <h1>{title}</h1>
        {sub && <p className="sub">{sub}</p>}
      </div>
      {actions && <div className="row">{actions}</div>}
    </div>
  );
}

export function Card({ tight, className = "", children, ...rest }: React.HTMLAttributes<HTMLDivElement> & { tight?: boolean }) {
  return (
    <div className={`card${tight ? " tight" : ""}${className ? " " + className : ""}`} {...rest}>
      {children}
    </div>
  );
}

export function Alert({ tone, icon = "!", children, action }: { tone?: "red" | "teal"; icon?: ReactNode; children: ReactNode; action?: ReactNode }) {
  return (
    <div className={`alert${tone ? " " + tone : ""}`} style={{ flexWrap: "wrap" }} role={tone === "red" ? "alert" : "status"}>
      <span aria-hidden="true">{icon}</span>
      {/* On a phone the action drops below the text, and a long file name wraps. */}
      <div style={{ flex: "1 1 160px", minWidth: 0, overflowWrap: "anywhere" }}>{children}</div>
      {action}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <span className="serif">{title}</span>
      {children && <p className="muted">{children}</p>}
      {action}
    </div>
  );
}

export const Skeleton = ({ height = 120 }: { height?: number }) => <div className="skeleton" style={{ height }} aria-hidden="true" />;

export function Bar({ value, label }: { value: number; label?: string }) {
  const pct = Math.max(0, Math.min(100, value * 100));
  return (
    <div className="bar" role="progressbar" aria-label={label} aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
      <i style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Left/Right, Home and End move through a tablist or radiogroup and select, as its role promises. */
function arrowSelect(e: ReactKeyboardEvent<HTMLElement>) {
  const options = [...e.currentTarget.querySelectorAll("button")];
  const at = options.indexOf(e.target as HTMLButtonElement);
  const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: options.length - 1 }[e.key];
  if (at < 0 || to === undefined) return;
  e.preventDefault();
  const next = options.at(to % options.length)!;
  next.focus();
  next.click();
}

/** Segmented control (single choice). */
export function Seg<T extends string>({
  options,
  value,
  onChange,
  label,
  tabs,
}: {
  options: readonly (readonly [T, ReactNode])[];
  value: T;
  onChange: (v: T) => void;
  label: string;
  /** Render as a tablist (for view switches) instead of a radio group. */
  tabs?: boolean;
}) {
  return (
    <div className="seg" role={tabs ? "tablist" : "radiogroup"} aria-label={label} onKeyDown={arrowSelect}>
      {options.map(([k, l]) => (
        <button
          key={k}
          type="button"
          role={tabs ? "tab" : "radio"}
          aria-selected={tabs ? value === k : undefined}
          aria-checked={tabs ? undefined : value === k}
          onClick={() => onChange(k)}
        >
          {l}
        </button>
      ))}
    </div>
  );
}

/** Underlined tabs with optional counts. */
export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
}: {
  tabs: readonly (readonly [T, ReactNode, number?])[];
  value: T;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div className="tabs" role="tablist" aria-label={label} onKeyDown={arrowSelect}>
      {tabs.map(([k, l, n]) => (
        <button key={k} type="button" role="tab" aria-selected={value === k} onClick={() => onChange(k)}>
          {l}
          {n !== undefined && <span className="count">{n}</span>}
        </button>
      ))}
    </div>
  );
}

/** Status of a concept/stage, coloured like the graph. */
export type StatusTone = "done" | "progress" | "available" | "locked" | "review" | "known";
export const STATUS_LABEL: Record<StatusTone, string> = {
  done: "Done",
  progress: "In progress",
  available: "Available",
  locked: "Locked",
  review: "Needs review",
  known: "Already known",
};
export function Status({ tone, label }: { tone: StatusTone; label?: string }) {
  return (
    <span className="legend">
      <span className={`st-${tone}`}>
        <i className="dot" />
        {label ?? STATUS_LABEL[tone]}
      </span>
    </span>
  );
}
export function Legend({
  tones = Object.keys(STATUS_LABEL) as StatusTone[],
  labels = STATUS_LABEL,
}: {
  tones?: StatusTone[];
  labels?: Partial<Record<StatusTone, string>>;
}) {
  return (
    <div className="legend">
      {tones.map((t) => (
        <span key={t} className={`st-${t}`}>
          <i className="dot" />
          {labels[t] ?? STATUS_LABEL[t]}
        </span>
      ))}
    </div>
  );
}

/** "⋯" menu for less-used actions. */
export function More({ items, label = "More actions" }: { items: { label: string; run: () => void; disabled?: boolean }[]; label?: string }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);
  return (
    <div className="more" ref={ref}>
      <button type="button" className="icon-btn" aria-label={label} aria-haspopup="menu" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        ⋯
      </button>
      <div className="menu" role="menu" id={id} hidden={!open}>
        {items.map((it) => (
          <button
            key={it.label}
            type="button"
            role="menuitem"
            disabled={it.disabled}
            onClick={() => {
              setOpen(false);
              it.run();
            }}
          >
            {it.label}
          </button>
        ))}
      </div>
    </div>
  );
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Modal dialog. Esc and the backdrop close it; focus moves into it once, stays inside it (Tab
 * wraps) and returns on close. `onClose` may be a new function on every render: it is read
 * through a ref, so a parent re-render (e.g. typing in a field of the modal) does not move focus.
 */
export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const card = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    const first = card.current?.querySelector<HTMLElement>("button.primary, input, select, textarea, button");
    first?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeRef.current();
      else if (e.key === "Tab" && card.current) {
        const list = [...card.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
        if (!list.length) return;
        const a = list[0];
        const z = list[list.length - 1];
        const inside = card.current.contains(document.activeElement);
        if (e.shiftKey && (document.activeElement === a || !inside)) {
          e.preventDefault();
          z.focus();
        } else if (!e.shiftKey && (document.activeElement === z || !inside)) {
          e.preventDefault();
          a.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      prev?.focus?.();
    };
  }, []);
  return (
    <div className="modal" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal-card" ref={card} role="dialog" aria-modal="true" aria-label={title} style={wide ? { width: "min(760px,100%)" } : undefined}>
        {children}
      </div>
    </div>
  );
}

// ---- toast ----
const ToastCtx = createContext<(msg: string) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState("");
  const [show, setShow] = useState(false);
  const t = useRef(0);
  const toast = useCallback((m: string) => {
    setMsg(m);
    setShow(true);
    clearTimeout(t.current);
    t.current = window.setTimeout(() => setShow(false), 2400);
  }, []);
  useEffect(() => () => clearTimeout(t.current), []);
  return (
    <ToastCtx.Provider value={toast}>
      {children}
      <div className={`toast${show ? " show" : ""}`} role="status" aria-live="polite">
        {msg}
      </div>
    </ToastCtx.Provider>
  );
}

/** Sun (light) or crescent moon (dark) glyph shared by the topbar toggle and Settings. */
export function ThemeIcon({ mode }: { mode: ThemeMode }) {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      {mode === "dark" ? (
        <path d="M15.8 12.6A6.5 6.5 0 0 1 7.4 4.2a6.5 6.5 0 1 0 8.4 8.4z" />
      ) : (
        <>
          <circle cx="10" cy="10" r="3.5" />
          <path d="M10 2.5v2 M10 15.5v2 M2.5 10h2 M15.5 10h2 M4.7 4.7l1.4 1.4 M13.9 13.9l1.4 1.4 M4.7 15.3l1.4-1.4 M13.9 6.1l1.4-1.4" />
        </>
      )}
    </svg>
  );
}
