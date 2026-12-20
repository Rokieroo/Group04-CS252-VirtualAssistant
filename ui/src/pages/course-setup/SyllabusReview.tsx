import { TabList, Tab } from "@astryxdesign/core/TabList";
import { manuallyReviewable, warningKey } from "../../api/syllabus";
import { DateField } from "../../components/DateField";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { SyllabusDraft, Warning } from "../../api/core";
type Sections = Pick<
  SyllabusDraft,
  "outcomes" | "weeks" | "assessments" | "textbooks"
>;
type ReviewTab = keyof Sections;
const tabs: { id: ReviewTab; label: string }[] = [
  { id: "outcomes", label: "Learning outcomes" },
  { id: "weeks", label: "Weeks & topics" },
  { id: "assessments", label: "Assessments" },
  { id: "textbooks", label: "Textbooks" },
];

const capital = (word: string) => word[0].toUpperCase() + word.slice(1);

/** A repeated warning once, with every row it covers (#290); reviewable ones stay apart. */
function grouped(warnings: Warning[]) {
  const groups = new Map<string, { warning: Warning; paths: string[] }>();
  for (const w of warnings) {
    const key =
      manuallyReviewable.has(w.code) || w.code === "offline_unreadable"
        ? warningKey(w)
        : `${w.code}:${w.message}`;
    const group = groups.get(key) ?? { warning: w, paths: [] };
    if (w.path) group.paths.push(w.path);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/** "weeks 1–10" by the week numbers shown, consecutive ones as a range; else the paths. */
function where(paths: string[], shown: SyllabusDraft["weeks"]) {
  const rows = paths.map((p) => /^weeks\.(\d+)$/.exec(p)?.[1]);
  if (paths.length < 2 || !rows.every(Boolean)) return paths.join(", ");
  const weeks = rows.map((row) => shown[Number(row)]?.week ?? Number(row) + 1);
  return weeks.every((w, i) => !i || w === weeks[i - 1] + 1)
    ? `weeks ${weeks[0]}–${weeks[weeks.length - 1]}`
    : `weeks ${weeks.join(", ")}`;
}

type Props = {
  k12?: boolean;
  draft: SyllabusDraft;
  update: (change: Partial<SyllabusDraft>) => void;
  warnings: Warning[];
  blocked: boolean;
  busy: boolean;
  mock: boolean;
  confirm: () => void;
  generate: () => void;
  onBack: () => void;
  sourceChip: (page?: number) => ReactNode;
  /** Re-parse the same upload with the model; offered when the offline parser read nothing. */
  onParseWithAi?: () => void;
};
export function SyllabusReview({
  k12 = false,
  draft,
  update,
  warnings,
  blocked,
  busy,
  mock,
  confirm,
  generate,
  onBack,
  sourceChip,
  onParseWithAi,
}: Props) {
  const fieldPrefix = useId();
  const nextStep = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (draft.status === "confirmed" && !busy) nextStep.current?.focus();
  }, [draft.status, busy]);
  const [reviewTab, setReviewTab] = useState<ReviewTab>("outcomes");
  // Rows have no ids, so a row is addressed by its index in its section.
  const editRow = <K extends ReviewTab>(
    key: K,
    index: number,
    change: Partial<Sections[K][number]>,
  ) =>
    update({
      [key]: (draft[key] as Sections[K][number][]).map((row, j) =>
        j === index ? { ...row, ...change } : row,
      ),
    });
  const removeRow = (key: ReviewTab, index: number) =>
    update({
      [key]: (draft[key] as Sections[ReviewTab][number][]).filter(
        (_, j) => j !== index,
      ),
    });
  return (
    <section className="card core-panel" aria-labelledby="s4-title">
      <fieldset aria-busy={busy} disabled={busy} className="core-review-form">
        <div>
          <span className="core-kicker">Review</span>
          <h2 id="s4-title">Review syllabus</h2>
          <p>Edit each section before confirming.</p>
        </div>
        {warnings.length > 0 && (
          <div className="core-warning" role="alert">
            {grouped(warnings).map(({ warning: w, paths }, i) => (
              <div key={warningKey(w) + i}>
                <p>
                  {paths.length > 0 && <strong>{where(paths, draft.weeks)}: </strong>}
                  {w.message}
                </p>
                {manuallyReviewable.has(w.code) && (
                  <label>
                    <input
                      type="checkbox"
                      onChange={() =>
                        update({
                          reviewed_warnings: [
                            ...(draft.reviewed_warnings ?? []),
                            warningKey(w),
                          ],
                        })
                      }
                    />
                    I have checked the source page and corrected any missing or
                    inaccurate content.
                  </label>
                )}
                {w.code === "offline_unreadable" && onParseWithAi && (
                  <button className="primary-action" onClick={onParseWithAi}>
                    Parse with AI
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        <details>
          <summary>Course information</summary>
          <div className="core-fields">
            {[
              "code",
              "title",
              "credits",
              "term_start",
              "term_end",
              "language",
            ].map((key) => {
              const labelText = {
                code: "Course code",
                title: "Course title",
                credits: "Credits",
                term_start: "Start date",
                term_end: "End date",
                language: "Language",
              }[key]!;
              if (key.startsWith("term_")) {
                const fieldId = `${fieldPrefix}-course-${key}`;
                return (
                  <div key={key} className="core-field">
                    <label htmlFor={fieldId}>{labelText}</label>
                    <DateField
                      id={fieldId}
                      pickerLabel={
                        k12
                          ? `Chọn ngày cho ${labelText}`
                          : `Pick date for ${labelText}`
                      }
                      value={String(draft.course?.[key]?.value ?? "")}
                      onChange={(val) =>
                        update({
                          course: {
                            ...draft.course,
                            [key]: {
                              ...draft.course?.[key],
                              value: val,
                            },
                          },
                        })
                      }
                    />
                    {sourceChip(draft.course?.[key]?.source_page)}
                  </div>
                );
              }
              return (
                <label key={key}>
                  {labelText}
                  <input
                    type="text"
                    value={draft.course?.[key]?.value ?? ""}
                    onChange={(e) =>
                      update({
                        course: {
                          ...draft.course,
                          [key]: {
                            ...draft.course?.[key],
                            value: e.target.value,
                          },
                        },
                      })
                    }
                  />
                  {sourceChip(draft.course?.[key]?.source_page)}
                </label>
              );
            })}
          </div>
        </details>
        <TabList
          className="study-tabs"
          role="tablist"
          aria-label="Syllabus sections"
          size="lg"
          hasDivider
          value={reviewTab}
          onChange={(value) => setReviewTab(value as ReviewTab)}
        >
          {tabs.map((t) => (
            <Tab
              key={t.id}
              value={t.id}
              label={k12 ? ({ outcomes: "Mục tiêu", weeks: "Tuần và chủ đề", assessments: "Đánh giá", textbooks: "Sách giáo khoa" })[t.id] : t.label}
              id={`review-tab-${t.id}`}
              panelId="review-panel"
              onFocusCapture={() => setReviewTab(t.id)}
            />
          ))}
        </TabList>
        <div className="core-review-columns">
          <div
            role="tabpanel"
            id="review-panel"
            aria-labelledby={`review-tab-${reviewTab}`}
            className="core-fields"
          >
            {reviewTab === "outcomes" && (
              <>
                {draft?.outcomes.map((o, i) => (
                  <div className="core-row" key={i}>
                    <label>
                      CLO code
                      <input
                        value={o.code}
                        onChange={(e) =>
                          editRow("outcomes", i, { code: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      Outcome description
                      <input
                        value={o.description}
                        onChange={(e) =>
                          editRow("outcomes", i, {
                            description: e.target.value,
                          })
                        }
                      />
                    </label>
                    <label>
                      Bloom level
                      <select
                        value={o.bloom_level ?? "understand"}
                        onChange={(e) =>
                          editRow("outcomes", i, {
                            bloom_level: e.target.value,
                          })
                        }
                      >
                        {[
                          "remember",
                          "understand",
                          "apply",
                          "analyze",
                          "evaluate",
                          "create",
                        ].map((level) => (
                          <option key={level} value={level}>
                            {capital(level)}
                          </option>
                        ))}
                      </select>
                    </label>
                    {sourceChip(o.source_page)}
                    <button onClick={() => removeRow("outcomes", i)}>
                      Delete
                    </button>
                  </div>
                ))}
                <button
                  onClick={() =>
                    draft &&
                    update({
                      outcomes: [
                        ...draft.outcomes,
                        {
                          code: `CLO${draft.outcomes.length + 1}`,
                          description: "",
                        },
                      ],
                    })
                  }
                >
                  + Add learning outcome
                </button>
              </>
            )}
            {reviewTab === "weeks" && (
              <>
                {draft?.weeks.map((w, i) => (
                  <div className="core-row" key={i}>
                    <label>
                      {k12 ? "Tuần" : "Week"}
                      <input
                        type="number"
                        min="1"
                        value={w.week}
                        onChange={(e) =>
                          editRow("weeks", i, { week: Number(e.target.value) })
                        }
                      />
                    </label>
                    <fieldset>
                      <legend>{k12 ? "Chủ đề" : "Topics"}</legend>
                      {w.topics.map((title, index) => {
                        const details = w.topics.map((_, j) => w.topic_details?.[j] ?? {});
                        const detail = details[index];
                        const custom = detail.origin === "user_custom";
                        return <div key={index}>
                          <label>{k12 ? "Chủ đề" : "Topic"} {index + 1}
                            <input value={title} onChange={e => editRow("weeks", i, {
                              topics: w.topics.map((value, j) => j === index ? e.target.value : value),
                            })} />
                          </label>
                          <small>{custom ? (k12 ? "Tự thêm" : "Added by you")
                            : detail.origin === "syllabus" ? (k12 ? "Syllabus gốc" : "Original syllabus")
                            : (k12 ? "Chủ đề hiện có" : "Existing topic")}</small>
                          {custom ? <button onClick={() => editRow("weeks", i, {
                            topics: w.topics.filter((_, j) => j !== index),
                            topic_details: details.filter((_, j) => j !== index),
                          })}>{k12 ? "Xóa chủ đề" : "Remove topic"} {index + 1}</button> :
                            <label><input type="checkbox" checked={!!detail.hidden} onChange={e => editRow("weeks", i, {
                              topic_details: details.map((d, j) => j === index ? { ...d, hidden: e.target.checked } : d),
                            })} />{k12 ? "Ẩn chủ đề trong tuần" : "Hide topic from weekly content"}</label>}
                        </div>;
                      })}
                      <button onClick={() => editRow("weeks", i, {
                        topics: [...w.topics, ""],
                        topic_details: [...w.topics.map((_, j) => w.topic_details?.[j] ?? {}), { origin: "user_custom" }],
                      })}>{k12 ? "Thêm chủ đề" : "Add topic"}</button>
                    </fieldset>
                    <label>
                      {k12 ? "Tài liệu đọc (mỗi dòng một mục)" : "Readings (one per line)"}
                      <textarea
                        value={(w.readings ?? []).join("\n")}
                        onChange={(e) =>
                          editRow("weeks", i, {
                            readings: e.target.value.split("\n"),
                          })
                        }
                      />
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={w.estimated ?? false}
                        onChange={(e) =>
                          editRow("weeks", i, { estimated: e.target.checked })
                        }
                      />
                      {k12 ? "Tuần dự kiến" : "Estimated week"}
                    </label>
                    {sourceChip(w.source_page)}
                    <button disabled={w.topics.some((_, j) => w.topic_details?.[j]?.origin !== "user_custom")} onClick={() => removeRow("weeks", i)}>{k12 ? "Xóa" : "Delete"}</button>
                  </div>
                ))}
                <button
                  onClick={() =>
                    draft &&
                    update({
                      weeks: [
                        ...draft.weeks,
                        { week: draft.weeks.length + 1, topics: [""], topic_details: [{ origin: "user_custom" }] },
                      ],
                    })
                  }
                >
                  {k12 ? "+ Thêm tuần" : "+ Add week"}
                </button>
              </>
            )}
            {reviewTab === "assessments" && (
              <>
                {draft?.assessments.map((a, i) => (
                  <div className="core-row" key={i}>
                    <label>
                      Assessment name
                      <input
                        value={a.name}
                        onChange={(e) =>
                          editRow("assessments", i, { name: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      Weight %
                      <input
                        type="number"
                        min="0"
                        max="100"
                        value={a.weight}
                        onChange={(e) =>
                          editRow("assessments", i, {
                            weight: Number(e.target.value),
                          })
                        }
                      />
                    </label>
                    <label>
                      Week
                      <input
                        type="number"
                        min="1"
                        value={a.due_week ?? ""}
                        onChange={(e) =>
                          editRow("assessments", i, {
                            resolved_week: undefined,
                            due_week: Number(e.target.value) || null,
                            due_date: "",
                          })
                        }
                      />
                    </label>
                    <div className="core-field">
                      <label htmlFor={`${fieldPrefix}-assessment-due-${i}`}>
                        Due date (instead of week)
                      </label>
                      <DateField
                        id={`${fieldPrefix}-assessment-due-${i}`}
                        pickerLabel={
                          k12
                            ? `Chọn hạn nộp cho ${a.name || `bài kiểm tra ${i + 1}`}`
                            : `Pick due date for ${a.name || `assessment ${i + 1}`}`
                        }
                        value={a.due_date ?? ""}
                        onChange={(val) =>
                          editRow("assessments", i, {
                            due_date: val,
                            resolved_week: undefined,
                            due_week: val ? null : a.due_week,
                          })
                        }
                      />
                    </div>
                    <label>
                      Type
                      <select
                        value={a.kind ?? "other"}
                        onChange={(e) =>
                          editRow("assessments", i, { kind: e.target.value })
                        }
                      >
                        {[
                          "quiz",
                          "midterm",
                          "final",
                          "project",
                          "homework",
                          "other",
                        ].map((kind) => (
                          <option key={kind} value={kind}>
                            {capital(kind)}
                          </option>
                        ))}
                      </select>
                    </label>
                    {sourceChip(a.source_page)}
                    <button onClick={() => removeRow("assessments", i)}>
                      Delete
                    </button>
                  </div>
                ))}
                <button
                  onClick={() =>
                    draft &&
                    update({
                      assessments: [
                        ...draft.assessments,
                        { name: "", weight: 0, due_week: null },
                      ],
                    })
                  }
                >
                  + Add assessment
                </button>
              </>
            )}
            {reviewTab === "textbooks" && (
              <>
                {draft?.textbooks.map((b, i) => (
                  <div className="core-row" key={i}>
                    <label>
                      Textbook title
                      <input
                        value={b.title}
                        onChange={(e) =>
                          editRow("textbooks", i, { title: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      Author
                      <input
                        value={b.author}
                        onChange={(e) =>
                          editRow("textbooks", i, { author: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      Required
                      <select
                        value={
                          b.required === undefined
                            ? "unknown"
                            : String(b.required)
                        }
                        onChange={(e) =>
                          editRow("textbooks", i, {
                            required:
                              e.target.value === "unknown"
                                ? undefined
                                : e.target.value === "true",
                          })
                        }
                      >
                        <option value="unknown">Unknown</option>
                        <option value="true">Yes</option>
                        <option value="false">No</option>
                      </select>
                    </label>
                    {sourceChip(b.source_page)}
                    <button onClick={() => removeRow("textbooks", i)}>
                      Delete
                    </button>
                  </div>
                ))}
                <button
                  onClick={() =>
                    draft &&
                    update({
                      textbooks: [
                        ...draft.textbooks,
                        { title: "", author: "" },
                      ],
                    })
                  }
                >
                  + Add textbook
                </button>
              </>
            )}
          </div>
          <aside className="core-review-evidence">
            <h3>Source evidence</h3>
            <p>{draft.file_name}</p>
            <p>{draft.pages ? draft.pages + " pages" : "Pasted syllabus"}</p>
            <p>
              Select a page reference beside an extracted item to check the
              original text.
            </p>
            <dl>
              <dt>Learning outcomes</dt>
              <dd>{draft.outcomes.length}</dd>
              <dt>Weeks</dt>
              <dd>{draft.weeks.length}</dd>
              <dt>Assessments</dt>
              <dd>{draft.assessments.length}</dd>
              <dt>Textbooks</dt>
              <dd>{draft.textbooks.length}</dd>
            </dl>
          </aside>
        </div>
        {!mock && (
          <p className="hint">
            All reviewed fields and source pages are saved upon confirmation.
          </p>
        )}
        {draft.status === "confirmed" && (
          <p role="status">
            Syllabus review saved. You can now generate your roadmap.
          </p>
        )}
        {blocked && draft.status !== "confirmed" && (
          <p id="confirm-blocked" className="hint">
            To confirm, first:{" "}
            {[...new Set(warnings.filter((w) => w.blocking).map((w) => w.message))].join(" ")}
          </p>
        )}
        <div className="core-actions">
          <button onClick={() => onBack()}>Re-upload</button>
          <button
            className="primary-action"
            aria-describedby={blocked ? "confirm-blocked" : undefined}
            disabled={blocked || busy || draft?.status === "confirmed"}
            onClick={confirm}
          >
            {draft?.status === "confirmed"
              ? "Confirmed"
              : "Confirm syllabus"}
          </button>
          <button
            disabled={draft?.status !== "confirmed" || busy}
            ref={nextStep}
            onClick={generate}
          >
            Generate roadmap →
          </button>
        </div>
      </fieldset>
    </section>
  );
}
