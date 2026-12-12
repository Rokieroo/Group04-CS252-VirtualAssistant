/**
 * Stage preview for the roadmap graph: picking a node slides this panel in from the right with
 * the stage's week, status, prerequisites, what it unlocks and its top sources. "Open stage"
 * moves on to the stage page. Esc or ✕ closes it and focus returns to the node.
 */
import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { nodeSources } from "../../../api/materials";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { Button, IconButton, Skeleton } from "../../ui/kit";
import type { Labels } from "./labels";
import type { RoadmapModel, Stage } from "./model";

export function StagePeek({
  stage,
  model,
  L,
  closing,
  onPick,
  onClose,
}: {
  stage: Stage;
  model: RoadmapModel;
  L: Labels;
  /** Plays the exit animation; the parent unmounts the panel when it ends. */
  closing: boolean;
  onPick: (id: string) => void;
  onClose: () => void;
}) {
  const P = L.peek;
  const byId = new Map(model.stages.map((s) => [s.id, s]));
  const first = model.edges.filter(([, b]) => b === stage.id).flatMap(([a]) => byId.get(a) ?? []);
  const then = model.edges.filter(([a]) => a === stage.id).flatMap(([, b]) => byId.get(b) ?? []);
  const sources = useAsync(() => nodeSources(stage.id).then((r) => r.sources.filter((s) => s.personal_state !== "hidden").slice(0, 3)), [stage.id]);
  const heading = useRef<HTMLHeadingElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, [stage.id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const rel = (list: Stage[]) =>
    list.length ? (
      <div className="rm-peek-rel">
        {list.map((s, i) => (
          <button key={s.id} type="button" className={`rm-peek-link st-${s.tone}`} style={{ ["--i" as string]: i }} onClick={() => onPick(s.id)}>
            <i className="dot" aria-hidden="true" />
            <span>{s.title}</span>
          </button>
        ))}
      </div>
    ) : (
      <p className="faint rm-peek-none">{P.none}</p>
    );

  // Portalled so it sits above the shell, like the other side panels.
  return createPortal(
    <section className={`drawer rm-peek${closing ? " closing" : ""}`} role="dialog" aria-modal="false" aria-label={`${P.label}: ${stage.title}`}>
      <header>
        <div key={stage.id} className="rm-peek-swap">
          <div className="kicker">
            {stage.week != null ? `${L.week} ${stage.week}` : L.unscheduled} · <span className={`st-${stage.tone}`}>{L.status[stage.tone]}</span>
          </div>
          <h2 ref={heading} tabIndex={-1} style={{ marginTop: 6 }}>
            {stage.title}
          </h2>
          <div className="faint mono rm-peek-meta">
            {stage.minutes} {L.min}
          </div>
        </div>
        <IconButton label={P.close} onClick={onClose}>
          ✕
        </IconButton>
      </header>
      <div className="body">
        <div key={stage.id} className="rm-peek-swap stack" style={{ gap: 18 }}>
          <div>
            <div className="kicker">{P.learnFirst}</div>
            {rel(first)}
          </div>
          <div>
            <div className="kicker">{P.unlocks}</div>
            {rel(then)}
          </div>
          <div>
            <div className="kicker">{P.sources}</div>
            {sources.loading ? (
              <Skeleton height={44} />
            ) : sources.data?.length ? (
              <div className="rm-peek-rel">
                {sources.data.map((s, i) => (
                  <div key={s.id} className="rm-peek-src" style={{ ["--i" as string]: i }}>
                    <span>{s.title}</span>
                    <span className="faint">{s.kind === "user_material" ? P.yourUpload : s.provider || s.institution || ""}</span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="faint rm-peek-none">{P.noSources}</p>
            )}
          </div>
        </div>
      </div>
      <footer>
        <Button variant="primary" href={href("stage", stage.id)}>
          {stage.tone === "locked" ? P.openLocked : P.open} →
        </Button>
      </footer>
    </section>,
    document.body,
  );
}
