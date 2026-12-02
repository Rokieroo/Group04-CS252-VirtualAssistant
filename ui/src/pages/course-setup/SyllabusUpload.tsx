import { Icon } from "@astryxdesign/core/Icon";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useRef, useState } from "react";
import type { UploadOptions } from "../../api/core";
import { currentCourse } from "../../api/courses";

type Props = {
  busy: boolean;
  mock: boolean;
  /** The opened course; the preview's sample course when there is none. */
  courseName?: string;
  onUpload: (input: File | string, options?: UploadOptions) => void;
};

/** S3: selecting input and submitting it are separate, deliberate actions. */
export function SyllabusUpload({ busy, mock, courseName, onUpload }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [paste, setPaste] = useState(false);
  const [goals, setGoals] = useState(false);
  return (
    <>
      <div className="core-setup-columns">
        <section
          className="card core-panel core-upload"
          aria-labelledby="s3-title"
        >
          <h2 id="s3-title">Course details</h2>
          <TextInput
            label="Course name"
            value={courseName || currentCourse.name}
            isReadOnly
            onChange={() => {}}
            size="lg"
            containerClassName="study-field"
            controlClassName="study-field-control"
          />
          <div>
            <span className="core-field-label">Syllabus file</span>
            <div
              className="core-drop"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (!busy && e.dataTransfer.files[0]) {
                  setFile(e.dataTransfer.files[0]);
                  setPaste(false);
                }
              }}
            >
              <span className="core-upload-icon" aria-hidden="true">
                <Icon icon="upload" size="lg" />
              </span>
              <strong>
                {file ? file.name : "Drop your syllabus file here"}
              </strong>
              <p>Supported formats: PDF, DOCX and TXT (up to 20 MB)</p>
              <input
                ref={input}
                type="file"
                hidden
                accept=".pdf,.docx,.txt"
                aria-label="Syllabus file"
                onChange={(e) => {
                  setFile(e.target.files?.[0] ?? null);
                  setPaste(false);
                }}
              />
              <button
                className="primary-action"
                disabled={busy}
                onClick={() => input.current?.click()}
              >
                Select a file
              </button>
            </div>
          </div>
          <button
            className="core-text-button"
            disabled={busy}
            aria-expanded={paste}
            onClick={() => setPaste(!paste)}
          >
            Prefer text? Paste your syllabus instead
          </button>
          {paste && (
            <label>
              Syllabus text
              <textarea
                className="study-syllabus-text"
                disabled={busy}
                maxLength={120000}
                rows={6}
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={
                  goals
                    ? "One goal or chapter per line, e.g. Recursion, Sorting, Binary trees…"
                    : "Paste learning outcomes, weekly topics and assessments…"
                }
              />
            </label>
          )}
          {paste && (
            <label className="core-checkbox">
              <input
                type="checkbox"
                disabled={busy}
                checked={goals}
                onChange={(e) => setGoals(e.target.checked)}
              />
              I have no syllabus: these are my learning goals or a table of
              contents
            </label>
          )}
          <p className="hint">
            We keep page references so extracted data can be verified.
          </p>
          {mock ? (
            <p className="hint">
              Preview reads weeks, CLOs and assessments from your file in this
              browser with simple rules; nothing is uploaded. The full app
              extracts with AI.
            </p>
          ) : (
            <p className="hint">
              PDF/DOCX/TXT files and pasted text are parsed for your review before saving.
            </p>
          )}
        </section>
        <aside className="card core-panel core-setup-aside">
          <h3>What happens next?</h3>
          <ol className="core-next-steps">
            <li>
              <span>01</span>
              <div>
                <strong>Upload</strong>
                <p>Choose PDF, DOCX, TXT or paste text.</p>
              </div>
            </li>
            <li>
              <span>02</span>
              <div>
                <strong>Review</strong>
                <p>Verify weeks, outcomes and assessments.</p>
              </div>
            </li>
            <li>
              <span>03</span>
              <div>
                <strong>Generate</strong>
                <p>Approve a personalized study roadmap.</p>
              </div>
            </li>
          </ol>
          <div className="core-control-note">
            <strong>✓ You stay in control</strong>
            <p>
              The AI proposes a draft. You can edit everything before approving
              your roadmap.
            </p>
          </div>
        </aside>
      </div>
      <div className="core-upload-footer">
        <span>Upload → Review → Approve</span>
        <button
          className="primary-action"
          disabled={busy || (paste ? !text.trim() : !file)}
          onClick={() => {
            const value = paste ? text : file;
            if (value) onUpload(value, { goals: paste && goals });
          }}
        >
          Continue to review →
        </button>
      </div>
    </>
  );
}
