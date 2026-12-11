/**
 * AI roadmap proposals (port of the classic CourseWorkspaceView ProposalReview): request
 * suggestions, Accept / Skip / Edit / Ask Mina per change, apply the accepted ones. An Apply
 * whose reply was lost keeps its request (same idempotency key) so "Retry apply" can never
 * apply the changes twice (PR #402).
 */
import { forwardRef, useImperativeHandle, useRef, useState } from "react";
import { BackendError } from "../../../api/backend";
import { acceptChanges, proposeChanges, type Proposal } from "../../../api/courseWorkspace";
import { useMina } from "../../shell/mina";
import { Alert, Button, Card } from "../../ui/kit";
import { scrollBehavior } from "../../ui/motion";
import type { Labels } from "./labels";
import type { Workspace } from "./model";

type AcceptRequest = Parameters<typeof acceptChanges>;
type Change = Proposal["changes"][number];

export function describeChange(change: Change, k12: boolean) {
  const value = change.to_value;
  const fields = value && typeof value === "object" ? (value as Record<string, unknown>) : {};
  const minutes = k12 ? "phút" : "min";
  switch (change.action) {
    case "adjust_minutes":
      return (k12 ? "Thời lượng mới" : "New study time") + " · " + String(value) + " " + minutes;
    case "skip_known":
      return k12 ? "Bỏ qua nội dung đã biết" : "Skip this familiar topic";
    case "add_foundation":
      return [k12 ? "Bổ sung kiến thức nền" : "Add foundation lesson", fields.title, fields.duration_minutes ? `${String(fields.duration_minutes)} ${minutes}` : ""]
        .filter(Boolean)
        .join(" · ");
    case "split_week": {
      const details = [
        fields.part_minutes != null ? `${String(fields.part_minutes)} ${minutes}` : "",
        fields.next_week != null ? `${k12 ? "vào tuần" : "in week"} ${String(fields.next_week)}` : "",
      ]
        .filter(Boolean)
        .join(" ");
      return [k12 ? "Chia bài" : "Split lesson", details].filter(Boolean).join(" · ");
    }
    case "reorder_within_week": {
      const raw = fields.position ?? fields.order ?? value;
      const target = typeof raw === "string" || typeof raw === "number" ? String(raw) : "";
      return [k12 ? "Vị trí mới trong tuần" : "New position within week", target].filter(Boolean).join(" · ");
    }
    default:
      return change.action.replaceAll("_", " ");
  }
}

export interface ProposalsHandle {
  /** Open the panel, optionally with a goal, and focus the goal field. */
  open: (goal?: string) => void;
}

export const Proposals = forwardRef<ProposalsHandle, { courseId: string; ws: Workspace; L: Labels; k12: boolean; onRefresh: (notice: string) => void }>(
  function Proposals({ courseId, ws, L, k12, onRefresh }, ref) {
    const mina = useMina();
    const box = useRef<HTMLDetailsElement>(null);
    const goalInput = useRef<HTMLInputElement>(null);
    const [isOpen, setOpen] = useState(false);
    const [goal, setGoal] = useState("");
    const [hours, setHours] = useState(5);
    const [level, setLevel] = useState("basic");
    const [proposal, setProposal] = useState<Proposal>();
    const [skipped, setSkipped] = useState<number[]>([]);
    const [chosen, setChosen] = useState<number[]>([]);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [original, setOriginal] = useState<{ goal: string; hours: number; level: string }>();
    // A lost Apply reply keeps its request so the retry reuses the idempotency key.
    const [pending, setPending] = useState<AcceptRequest>();
    const inFlight = useRef<symbol | null>(null);
    const [applying, setApplying] = useState(false);

    useImperativeHandle(ref, () => ({
      open(g) {
        setOpen(true);
        if (g !== undefined) {
          beginRevision();
          setGoal(g.slice(0, 500));
        }
        requestAnimationFrame(() => {
          box.current?.scrollIntoView?.({ block: "nearest", behavior: scrollBehavior() });
          goalInput.current?.focus();
        });
      },
    }));

    const title = ws.course_info.title;
    // An added foundation lesson has no stage yet: the server names it in node_title.
    const stageTitle = (c: Change) => ws.stages.find((s) => s.node_id === c.node_id)?.title ?? (c as Change & { node_title?: string | null }).node_title ?? undefined;
    const locked = busy || applying || Boolean(pending);

    function beginRevision() {
      if (proposal && !original) setOriginal({ goal, hours, level });
      setError("");
    }
    function refresh(message: string) {
      inFlight.current = null;
      setApplying(false);
      setPending(undefined);
      setNotice(message);
      onRefresh(message);
    }
    async function submitApply(request: AcceptRequest) {
      if (inFlight.current) return;
      const owner = Symbol();
      inFlight.current = owner;
      setApplying(true);
      try {
        await acceptChanges(...request);
        if (inFlight.current !== owner) return;
        setProposal(undefined);
        setChosen([]);
        setSkipped([]);
        refresh(L.applied);
      } catch (e) {
        if (inFlight.current !== owner) return;
        if (!(e instanceof BackendError) || !e.status || e.status >= 500 || e.status === 408) {
          setPending(request);
        } else if (e.status === 404 || e.status === 409) {
          setProposal(undefined);
          setChosen([]);
          refresh(e.status === 404 ? L.gone : L.conflict);
        } else {
          setError(k12 ? "Không thể áp dụng thay đổi. Hãy kiểm tra lộ trình." : e.message);
        }
      } finally {
        if (inFlight.current === owner) {
          inFlight.current = null;
          setApplying(false);
        }
      }
    }
    async function apply() {
      if (busy) return;
      let request = pending;
      if (!request) {
        if (!proposal || !chosen.length) return;
        request = [courseId, proposal.proposal_id, [...chosen].sort((a, b) => a - b), crypto.getRandomValues(new Uint32Array(4)).join("-")];
      }
      setError("");
      await submitApply(request);
    }
    async function requestSuggestions() {
      setBusy(true);
      setError("");
      setNotice("");
      try {
        const result = await proposeChanges(courseId, hours, goal, level);
        setOriginal(undefined);
        setSkipped([]);
        setProposal(result);
        setChosen([]);
      } catch (e) {
        // 429: the proposal quota (#410); say so instead of "try again", which would fail again.
        setError(e instanceof BackendError && e.status === 429 ? L.quota : L.requestFailed);
      } finally {
        setBusy(false);
      }
    }
    const askMina = (extra: string, nodeId?: string, topic?: string) =>
      mina.open({ courseId, nodeId, topic, prompt: L.minaRevise(title, courseId, extra) });

    const validGoal = goal.trim() && hours > 0 && hours <= 80;
    return (
      <details className="card rm-prop" ref={box} open={isOpen || Boolean(pending)} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>
          <span className="rm-prop-title">{L.propTitle}</span>
          <span className="faint rm-prop-sub">{L.propSub}</span>
        </summary>
        {!ws.roadmap_id ? (
          <p className="muted">{L.needRoadmap}</p>
        ) : (
          <div className="stack rm-prop-body">
            <form
              className="rm-prop-form"
              onChange={beginRevision}
              onSubmit={(e) => {
                e.preventDefault();
                if (!locked && validGoal) void requestSuggestions();
              }}
            >
              <label className="field rm-hours">
                <span>{L.hours}</span>
                <input type="number" required min="0" max="80" step="any" disabled={locked} value={hours} onChange={(e) => setHours(Number(e.target.value))} />
              </label>
              <label className="field rm-goal">
                <span>{L.goal}</span>
                <input
                  type="text"
                  required
                  ref={goalInput}
                  maxLength={500}
                  disabled={locked}
                  placeholder={L.goalPh}
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                />
              </label>
              <label className="field rm-level">
                <span>{L.level}</span>
                <select disabled={locked} value={level} onChange={(e) => setLevel(e.target.value)}>
                  {["basic", "intermediate", "advanced"].map((l) => (
                    <option key={l} value={l}>
                      {L.levels[l]}
                    </option>
                  ))}
                </select>
              </label>
              <Button variant="primary" type="submit" disabled={locked || !validGoal}>
                {busy ? L.requesting : L.request}
              </Button>
            </form>

            {original && (
              <div className="row between rm-revising">
                <span className="faint">{L.revising}</span>
                <Button
                  sm
                  variant="ghost"
                  disabled={busy}
                  onClick={() => {
                    setGoal(original.goal);
                    setHours(original.hours);
                    setLevel(original.level);
                    setOriginal(undefined);
                    setError("");
                  }}
                >
                  {L.cancelRevision}
                </Button>
              </div>
            )}

            {proposal && !original && (
              <div className="stack">
                <p className="serif rm-prop-summary">{proposal.summary}</p>
                {proposal.changes.map((c, i) => {
                  const t = stageTitle(c) ?? L.change(i + 1);
                  const desc = describeChange(c, k12);
                  const isOn = chosen.includes(i);
                  const isSkipped = skipped.includes(i);
                  return (
                    <Card tight key={i} className={`rm-change${isOn ? " on" : ""}${isSkipped ? " skipped" : ""}`} role="group" aria-label={t}>
                      <div className="row between">
                        <span className="wiki">{t}</span>
                        {isOn && <span className="chip teal">{L.accepted}</span>}
                      </div>
                      <div>{desc}</div>
                      {c.reason && <div className="muted rm-reason">{c.reason}</div>}
                      <div className="row rm-change-act">
                        <Button
                          sm
                          variant={isOn ? "primary" : undefined}
                          aria-pressed={isOn}
                          disabled={locked}
                          onClick={() => {
                            setSkipped(skipped.filter((x) => x !== i));
                            setChosen(isOn ? chosen.filter((x) => x !== i) : [...chosen, i]);
                          }}
                        >
                          {isOn ? L.accepted : L.accept}
                        </Button>
                        <Button
                          sm
                          variant="ghost"
                          aria-pressed={isSkipped}
                          disabled={locked}
                          onClick={() => {
                            setChosen(chosen.filter((x) => x !== i));
                            setSkipped(isSkipped ? skipped.filter((x) => x !== i) : [...skipped, i]);
                          }}
                        >
                          {isSkipped ? L.undoSkip : L.skip}
                        </Button>
                        <Button
                          sm
                          variant="ghost"
                          disabled={locked}
                          onClick={() => {
                            beginRevision();
                            setGoal(L.revisePrefix(stageTitle(c) ?? title, desc).slice(0, 500));
                            goalInput.current?.focus();
                          }}
                        >
                          {L.edit}
                        </Button>
                        <Button sm variant="ghost" onClick={() => askMina(`${t}: ${desc}. ${c.reason ?? ""}`.trim(), c.node_id, stageTitle(c))}>
                          {L.askMina}
                        </Button>
                      </div>
                    </Card>
                  );
                })}
                <div className="row">
                  <Button variant="primary" disabled={locked || !chosen.length} onClick={() => void apply()}>
                    {applying ? L.applying : L.apply(chosen.length)}
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={locked}
                    onClick={() => {
                      setProposal(undefined);
                      setChosen([]);
                      setSkipped([]);
                    }}
                  >
                    {L.dismissProposal}
                  </Button>
                </div>
              </div>
            )}

            <div className="row">
              <Button sm variant="ghost" onClick={() => askMina(goal)}>
                {L.askMinaFix}
              </Button>
            </div>

            {pending && (
              <Alert
                tone="red"
                action={
                  <div className="row">
                    <Button sm disabled={busy || applying} onClick={() => void apply()}>
                      {L.retryApply}
                    </Button>
                    <Button sm variant="ghost" disabled={busy} onClick={() => refresh(L.checkReloaded)}>
                      {L.reloadCourse}
                    </Button>
                  </div>
                }
              >
                {L.uncertain}
              </Alert>
            )}
            {error && <Alert tone="red">{error}</Alert>}
            {notice && !pending && (
              <Alert tone="teal" icon="✓">
                {notice}
              </Alert>
            )}
          </div>
        )}
      </details>
    );
  },
);
