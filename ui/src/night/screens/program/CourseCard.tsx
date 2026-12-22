import { useId, useRef, useState, type ReactNode } from "react";
import { UPLOAD_ACCEPT } from "../../../concepts";
import { aiDraftLabel } from "../../data/courseOrigin";
import { Bar, Button, Chip, type Tone } from "../../ui/kit";
import {
  blockers,
  courseName,
  MAT_KINDS,
  prereqCandidates,
  prereqsOf,
  type CourseMats,
  type CourseState,
  type Labels,
  type MatKind,
} from "./model";
import type { ProgramCourse, ProgramMap } from "./programApi";

const STATE_TONE: Record<CourseState, Tone> = { built: "teal", ready: "lav", needs: "amber" };
const PROGRESS: Record<string, { en: string; vi: string }> = {
  verified_passed: { en: "Passed", vi: "Đã qua" },
  self_marked: { en: "Marked known", vi: "Đã biết" },
  in_progress: { en: "In progress", vi: "Đang học" },
  needs_review: { en: "Needs review", vi: "Cần ôn" },
  available: { en: "Ready to start", vi: "Sẵn sàng" },
  locked: { en: "Locked", vi: "Đang khoá" },
};
const ACCEPT_SYLLABUS = ".pdf,.docx,.txt";
const ACCEPT_MATERIAL = UPLOAD_ACCEPT;

export interface CardActions {
  onUpload: (course: ProgramCourse, kind: "syllabus" | MatKind, files: File[]) => void;
  onBuild: (course: ProgramCourse) => void;
  onOpen: (course: ProgramCourse) => void;
  onReview: (course: ProgramCourse) => void;
  onAddPrereq: (course: ProgramCourse, parentId: string) => void;
  onRemovePrereq: (course: ProgramCourse, parentId: string) => void;
  onFocus: (course: ProgramCourse | null) => void;
}

/** One course of the programme: state, progress, materials and what to do next. */
export function CourseCard({
  course,
  map,
  state,
  mats,
  busy,
  error,
  hasDraft,
  t,
  vi,
  tierLabel,
  actions,
}: {
  course: ProgramCourse;
  map: ProgramMap;
  state: CourseState;
  /** undefined while the course's files are loading. */
  mats: CourseMats | undefined;
  busy: string | null;
  error: string | null;
  hasDraft: boolean;
  t: Labels;
  vi: boolean;
  tierLabel: string;
  actions: CardActions;
}) {
  const titleId = useId();
  const lockId = useId();
  const [editing, setEditing] = useState(false);
  const [pick, setPick] = useState("");
  const pre = prereqsOf(course.id, map);
  const blocked = blockers(course, map);
  const candidates = prereqCandidates(course.id, map);
  const progress = Math.round(course.progress_pct || 0);
  const status = PROGRESS[course.status];

  const leave = (e: React.FocusEvent<HTMLElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) actions.onFocus(null);
  };

  const hiddenAsSyllabus = state === "built" && !mats?.syllabus ? (mats?.syllabusMaterial ?? null) : null;
  const fileOf = (k: MatKind) => mats?.files.filter((f) => f.kind === k) ?? [];
  const other = mats?.files.filter((f) => !f.kind && f.name !== hiddenAsSyllabus) ?? [];

  return (
    <article
      className={`card course-req pg-card ${state}`}
      aria-labelledby={titleId}
      aria-describedby={blocked.length ? lockId : undefined}
      aria-busy={busy ? true : undefined}
      data-course={course.id}
      onMouseEnter={() => actions.onFocus(course)}
      onMouseLeave={() => actions.onFocus(null)}
      onFocus={() => actions.onFocus(course)}
      onBlur={leave}
    >
      <div className="row between">
        <span className="code mono faint pg-code">
          {[course.code, tierLabel, course.origin === "curriculum_seed" ? (vi ? "khung chương trình" : "from curriculum") : aiDraftLabel(course.origin, vi)]
            .filter(Boolean)
            .join(" · ")}
        </span>
        <Chip tone={STATE_TONE[state]}>{t.state[state]}</Chip>
      </div>
      <h3 id={titleId} className="pg-title">
        {course.code && <span className="pg-sr">{`${course.code}: `}</span>}
        {course.title}
      </h3>

      <div className="pg-pre faint">
        {blocked.length ? (
          <span id={lockId} className="pg-lock">
            <span aria-hidden="true">🔒 </span>
            {t.locked(blocked.map(courseName).join(", "))}
          </span>
        ) : pre.length ? (
          <span>{t.after}</span>
        ) : (
          <span>{t.noPre}</span>
        )}
        {pre.map(({ edge, course: p }) => (
          <span key={p.id} className="pg-pre-item">
            <span className="chip pg-edge" title={edge.reason || undefined} tabIndex={edge.reason ? 0 : undefined} aria-label={edge.reason ? `${courseName(p)}: ${edge.reason}` : undefined}>
              {courseName(p)}
            </span>
            {editing && (
              <button type="button" className="icon-btn pg-x" aria-label={t.removePre(courseName(p))} title={t.removePre(courseName(p))} onClick={() => actions.onRemovePrereq(course, p.id)}>
                ✕
              </button>
            )}
          </span>
        ))}
        <button type="button" className="pg-link" aria-expanded={editing} onClick={() => setEditing((v) => !v)}>
          {editing ? t.doneEditing : t.editLinks}
        </button>
      </div>
      {editing && (
        <form
          className="row pg-add-pre"
          onSubmit={(e) => {
            e.preventDefault();
            if (!pick) return;
            actions.onAddPrereq(course, pick);
            setPick("");
          }}
        >
          <select aria-label={`${t.addPre} · ${courseName(course)}`} value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value="">{t.pick}</option>
            {candidates.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code ? `${c.code} · ${c.title}` : c.title}
              </option>
            ))}
          </select>
          <Button sm type="submit" disabled={!pick}>
            {t.add}
          </Button>
        </form>
      )}

      {state === "built" && (
        <div className="pg-progress">
          <div className="row between faint">
            <span>{status ? (vi ? status.vi : status.en) : ""}</span>
            <span className="mono">{t.done(progress)}</span>
          </div>
          <Bar value={progress / 100} />
        </div>
      )}

      <div className="mats">
        {mats === undefined ? (
          <div className="skeleton" style={{ height: 96 }} aria-hidden="true" />
        ) : (
          <>
            <MatRow
              kind="syllabus"
              label={t.syllabus}
              required
              t={t}
              course={course}
              value={mats.syllabus ?? (state === "built" ? (mats.syllabusMaterial ?? (vi ? "Đã dùng để dựng lộ trình" : "Used to build the roadmap")) : null)}
              empty={t.notYet}
              accept={ACCEPT_SYLLABUS}
              busy={busy === "syllabus"}
              locked={Boolean(busy)}
              onFiles={(f) => actions.onUpload(course, "syllabus", f)}
            />
            {MAT_KINDS.map((k) => (
              <MatRow
                key={k}
                kind={k}
                label={t.mat[k]}
                t={t}
                course={course}
                value={fileOf(k).map((f) => f.name).join(", ") || null}
                empty={t.optional}
                accept={ACCEPT_MATERIAL}
                multiple
                busy={busy === k}
                locked={Boolean(busy)}
                onFiles={(f) => actions.onUpload(course, k, f)}
              />
            ))}
            {other.length > 0 && (
              <div className="mat ok">
                <span className="mat-ic" aria-hidden="true">✓</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <b>{t.other}</b>
                  <div className="faint mat-v" title={other.map((f) => f.name).join(", ")}>
                    {other.map((f) => f.name).join(", ")}
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {error && (
        <p className="pg-error" role="alert">
          {error}
        </p>
      )}

      {state === "built" ? (
        <Button variant="primary" className="pg-wide" aria-label={`${t.open} · ${courseName(course)}`} onClick={() => actions.onOpen(course)}>
          {t.open}
        </Button>
      ) : state === "ready" ? (
        <div className="stack pg-actions">
          <Button
            variant="primary"
            className="pg-wide"
            disabled={Boolean(busy)}
            aria-label={`${busy === "build" ? (vi ? "Đang dựng" : "Building") : t.build} · ${courseName(course)}`}
            onClick={() => actions.onBuild(course)}
          >
            {busy === "build" ? (vi ? "Đang dựng…" : "Building…") : t.build}
          </Button>
          {hasDraft && (
            <button type="button" className="pg-link" onClick={() => actions.onReview(course)}>
              {t.review}
            </button>
          )}
        </div>
      ) : (
        <Button className="pg-wide" disabled>
          {t.addFirst}
        </Button>
      )}
    </article>
  );
}

function MatRow({
  label,
  required,
  value,
  empty,
  accept,
  multiple,
  busy,
  locked,
  onFiles,
  t,
  course,
  kind,
}: {
  kind: string;
  label: string;
  required?: boolean;
  value: string | null;
  empty: ReactNode;
  accept: string;
  multiple?: boolean;
  busy: boolean;
  /** Another upload or a build runs on this card: one at a time. */
  locked?: boolean;
  onFiles: (files: File[]) => void;
  t: Labels;
  course: ProgramCourse;
}) {
  const input = useRef<HTMLInputElement>(null);
  const cls = value ? " ok" : required ? " need" : "";
  const verb = value && !multiple ? t.replace : t.add;
  return (
    <div className={`mat${cls}`}>
      <span className="mat-ic" aria-hidden="true">
        {value ? "✓" : required ? "!" : "+"}
      </span>
      <div style={{ flex: 1, minWidth: 0 }}>
        <b>{label}</b>
        {required && <span className="faint"> · {t.neededToBuild}</span>}
        <div className="faint mat-v" title={value ?? undefined}>
          {value ?? empty}
        </div>
      </div>
      <button
        type="button"
        className={`btn sm${!value && required ? " primary" : ""}`}
        disabled={busy || locked}
        aria-label={`${verb} ${label.toLowerCase()} · ${courseName(course)}`}
        onClick={() => input.current?.click()}
      >
        {busy ? "…" : verb}
      </button>
      <input
        ref={input}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        aria-label={`${label} · ${courseName(course)}`}
        data-testid={`file-${course.id}-${kind}`}
        onChange={(e) => {
          const files = [...(e.target.files ?? [])];
          e.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
    </div>
  );
}
