import "./plan.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../../../api/backend";
import { fileInventory, pollActiveJobs, rememberJob, type Inventory } from "../../../api/courseFiles";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Chip, Empty, Head, Modal, Skeleton, Tabs, useToast } from "../../ui/kit";
import { countMaterials, loadCourseBooks, readEnrollment, uploadMaterial, writeEnrollment } from "./api";
import { SourceReader, useL } from "./common";
import { LibrarySaved } from "./LibrarySaved";
import { guessKind, toApiMaterialKind, type ApiMaterialKind } from "../program/model";

type Tab = "saved" | "mine" | "books" | "prepared";
const TABS: Tab[] = ["saved", "mine", "books", "prepared"];

/** Library (#340): saved sources, the learner's uploads, syllabus textbooks and prepared courses. */
export default function Library({ arg }: { arg?: string }) {
  const L = useL();
  useCrumb([L("Library", "Thư viện")]);
  const [tab, setTab] = useState<Tab>(TABS.includes(arg as Tab) ? (arg as Tab) : "saved");
  const [counts, setCounts] = useState<Partial<Record<Tab, number>>>({ prepared: 1 });
  const count = useCallback((t: Tab) => (n: number) => setCounts((c) => (c[t] === n ? c : { ...c, [t]: n })), []);
  const onSaved = useCallback((n: number) => count("saved")(n), [count]);
  const onMine = useCallback((n: number) => count("mine")(n), [count]);
  const onBooks = useCallback((n: number) => count("books")(n), [count]);
  // Every tab shows its count from the start, as in the design: the course in focus is counted
  // up front; a tab that loads its own list then keeps its count current.
  const { courses, course } = useApp();
  const first = course?.id || courses?.[0]?.id || "";
  useEffect(() => {
    if (!first) return;
    let live = true;
    const keep = (t: Tab) => (n: number) => live && setCounts((c) => (c[t] === undefined ? { ...c, [t]: n } : c));
    countMaterials(first).then(keep("mine"), () => undefined);
    loadCourseBooks(first).then((r) => keep("books")(r.books.length), () => undefined);
    return () => {
      live = false;
    };
  }, [first]);
  return (
    <>
      <Head title={L("Library", "Thư viện")} sub={L("Everything you saved, uploaded or enrolled in.", "Mọi tài liệu bạn đã lưu, tải lên hoặc đăng ký.")} />
      <Tabs
        label={L("Library sections", "Các mục thư viện")}
        value={tab}
        onChange={setTab}
        tabs={[
          ["saved", L("Saved", "Đã lưu"), counts.saved],
          ["mine", L("My materials", "Tài liệu của tôi"), counts.mine],
          ["books", L("Textbooks", "Sách giáo khoa"), counts.books],
          ["prepared", L("Prepared courses", "Khoá học có sẵn"), counts.prepared],
        ]}
      />
      <div role="tabpanel">
        {tab === "saved" && <LibrarySaved onCount={onSaved} />}
        {tab === "mine" && <MyMaterials onCount={onMine} />}
        {tab === "books" && <Textbooks onCount={onBooks} />}
        {tab === "prepared" && <Prepared />}
      </div>
    </>
  );
}

/** Pick one course; defaults to the course in focus. */
function useCoursePick() {
  const { courses, course } = useApp();
  const [picked, setPicked] = useState("");
  const id = picked || course?.id || courses?.[0]?.id || "";
  return { id, setPicked, courses: courses ?? [] };
}

function CoursePicker({ id, onChange, courses }: { id: string; onChange: (id: string) => void; courses: { id: string; title: string; code?: string | null }[] }) {
  const L = useL();
  if (courses.length < 2) return null;
  return (
    <select value={id} onChange={(e) => onChange(e.target.value)} aria-label={L("Course", "Môn học")}>
      {courses.map((c) => (
        <option key={c.id} value={c.id}>
          {c.code && !c.title.includes(c.code) ? `${c.code} · ${c.title}` : c.title}
        </option>
      ))}
    </select>
  );
}

// Python's str.strip() whitespace (str.isspace). Unlike String.prototype.trim it keeps U+FEFF.
const PY_SPACE = "[\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]";
const PY_STRIP = new RegExp(`^${PY_SPACE}+|${PY_SPACE}+$`, "g");

/**
 * The name the backend stores for an upload (app/ingest/base.py sanitize_file_name): the last
 * path segment, with "\" read as "/", stripped. Re-uploading a stored name replaces its pages
 * whatever their kind (routes_courses.py upload_source), so name checks compare these names.
 */
const backendFileName = (raw: string) => (raw.replace(/\\/g, "/").split("/").pop() ?? "").replace(PY_STRIP, "");
/** The filename a browser actually sends in multipart/form-data: it percent-escapes LF, CR and
 *  '"' (WHATWG form encoding), and the backend stores those escapes as-is. */
const wireFileName = (picked: string) => picked.replace(/\n/g, "%0A").replace(/\r/g, "%0D").replace(/"/g, "%22");

const STATUS: Record<string, [string, string, "teal" | "amber" | "red" | undefined]> = {
  uploaded: ["Uploaded", "Đã tải lên", undefined],
  queued: ["Queued", "Đang chờ", "amber"],
  running: ["Processing", "Đang xử lý", "amber"],
  done: ["Indexed", "Đã lập chỉ mục", "teal"],
  failed: ["Processing failed", "Xử lý lỗi", "red"],
  awaiting_roadmap: ["Waiting for a roadmap", "Chờ lộ trình", "amber"],
};

const MAX_JOB_POLLS = 40;
const JOB_POLL_MS = 3000;

function MyMaterials({ onCount }: { onCount: (n: number) => void }) {
  const L = useL();
  const toast = useToast();
  const { id, setPicked, courses } = useCoursePick();
  const path = "/courses/" + encodeURIComponent(id);
  // The inventory is tagged with its course so a stale one never vouches for another course's filenames.
  const [loaded, setLoaded] = useState<{ path: string; data: Inventory }>();
  const inv = loaded?.path === path ? loaded.data : undefined;
  const [error, setError] = useState("");
  const [pollTimedOut, setPollTimedOut] = useState(false);
  /** Messages from the last upload batch (rejected picks, failures, scan warnings). */
  const [notice, setNotice] = useState<string[]>([]);
  const [rev, setRev] = useState(0);
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState<string>();
  const [replace, setReplace] = useState<string>();
  const [matKind, setMatKind] = useState<"" | ApiMaterialKind>("");
  const input = useRef<HTMLInputElement>(null);
  const loads = useRef(0);
  const polls = useRef(0);

  useEffect(() => setNotice([]), [path]);
  useEffect(() => {
    polls.current = 0;
    setPollTimedOut(false);
  }, [path, rev]);
  useEffect(() => {
    if (!id) return;
    let active = true;
    const load = ++loads.current;
    setError("");
    fileInventory(path)
      .then((data) => {
        if (!active || load !== loads.current) return;
        setLoaded({ path, data });
        onCount(data.files.length);
      })
      .catch((e) => active && setError(errorMessage(e, L("Could not load your files.", "Không tải được tệp của bạn."))));
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, rev]);
  useEffect(() => setLoaded(undefined), [id]);

  // Poll only active /jobs/{id} entries, bounded to MAX_JOB_POLLS, then refresh full inventory once done.
  const activeNamesKey = (inv?.files ?? [])
    .filter((f) => f.status === "running" || f.status === "queued")
    .map((f) => f.name)
    .sort()
    .join("\u0000");
  useEffect(() => {
    if (!id || !activeNamesKey || pollTimedOut) return;
    const names = activeNamesKey.split("\u0000");
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      if (polls.current >= MAX_JOB_POLLS) {
        if (active) setPollTimedOut(true);
        return;
      }
      polls.current += 1;
      const { statuses, finished } = await pollActiveJobs(path, names);
      if (!active) return;
      if (Object.keys(statuses).length) {
        setLoaded((prev) => {
          if (!prev || prev.path !== path) return prev;
          return {
            path,
            data: {
              ...prev.data,
              files: prev.data.files.map((f) => (f.name in statuses ? { ...f, status: statuses[f.name] } : f)),
            },
          };
        });
      }
      if (finished) {
        setRev((n) => n + 1);
        return;
      }
      if (polls.current >= MAX_JOB_POLLS) {
        setPollTimedOut(true);
        return;
      }
      timer = setTimeout(() => void tick(), JOB_POLL_MS);
    };
    timer = setTimeout(() => void tick(), JOB_POLL_MS);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [id, path, activeNamesKey, pollTimedOut]);

  async function send(files: File[]) {
    if (!files.length) return;
    // Reserved syllabus filenames come from the inventory; without it an upload could overwrite a syllabus's pages.
    if (!inv) {
      setNotice([L("Your files are still loading. Try again once they appear.", "Tệp của bạn đang tải. Hãy thử lại khi chúng hiện ra.")]);
      return;
    }
    // This batch's own messages: kept apart from the file list's load error, which every reload
    // (including the one after a successful upload) clears.
    const msgs: string[] = [];
    setNotice([]);
    let sent = false;
    for (const file of files) {
      // The selected name goes to the server as-is (its own checks need it); the backend-normalized
      // key is only for comparing against stored names.
      const name = replace ?? file.name;
      const key = backendFileName(wireFileName(name));
      if (inv.reservedNames.some((n) => backendFileName(n) === key)) {
        msgs.push(L("A syllabus uses this filename. Choose a different name.", "Đề cương đang dùng tên tệp này. Hãy chọn tên khác."));
        continue;
      }
      if (replace && file.name.split(".").pop()?.toLowerCase() !== replace.split(".").pop()?.toLowerCase()) {
        msgs.push(L("Choose a replacement with the same file format.", "Hãy chọn tệp thay thế cùng định dạng."));
        continue;
      }
      if (!replace && inv.files.some((f) => backendFileName(f.name) === key) && !window.confirm(L(`Replace ${key} and its extracted exercises?`, `Thay ${key} và các bài tập đã trích xuất?`))) continue;
      setBusy(true);
      sent = true;
      try {
        const effectiveKind = matKind || toApiMaterialKind(guessKind(name));
        const res = await uploadMaterial(id, file, name, effectiveKind);
        rememberJob(path, key, res.mapping_job_id);
        toast(L("Uploaded. Pathly is indexing it page by page.", "Đã tải lên. Pathly đang lập chỉ mục từng trang."));
        if (res.warning === "scanned_pdf") msgs.push(L("The scan has little readable text. Check the extracted pages.", "Bản quét có ít chữ đọc được. Hãy kiểm tra các trang đã trích xuất."));
      } catch (e) {
        msgs.push(errorMessage(e, L("Upload failed. Check the file and retry.", "Tải lên thất bại. Kiểm tra tệp và thử lại.")));
      } finally {
        setBusy(false);
      }
    }
    setReplace(undefined);
    setNotice(msgs);
    if (sent) setRev((n) => n + 1);
  }

  if (!courses.length)
    return (
      <Empty title={L("No courses yet", "Chưa có môn học")} action={<Button variant="primary" href={href("upload")}>{L("Add a course", "Thêm môn học")}</Button>}>
        {L("Upload a syllabus first, then add your slides and notes here.", "Hãy tải đề cương lên trước, rồi thêm slide và ghi chú ở đây.")}
      </Empty>
    );
  const title = (nodeId: string) => inv?.nodes.find((n) => n.id === nodeId)?.title;
  return (
    <>
      <div className="row between pl-bar">
        <CoursePicker id={id} onChange={setPicked} courses={courses} />
        <span className="faint" style={{ fontSize: 12.5 }}>
          {L("Your uploads rank first in every stage’s sources.", "Tài liệu bạn tải lên luôn được ưu tiên trong mỗi bước học.")}
        </span>
        <div className="row" style={{ marginLeft: "auto" }}>
          <select value={matKind} onChange={(e) => setMatKind(e.target.value as "" | ApiMaterialKind)} aria-label={L("Material type", "Loại tài liệu")}>
            <option value="">{L("Auto-detect", "Tự phân loại")}</option>
            <option value="slides">{L("Lecture slides", "Slide bài giảng")}</option>
            <option value="textbook">{L("Textbook", "Giáo trình")}</option>
            <option value="past_exam">{L("Past exams", "Đề thi cũ")}</option>
            <option value="other">{L("Other files", "Tệp khác")}</option>
          </select>
          <Button variant="primary" sm disabled={busy || !inv} onClick={() => { setReplace(undefined); input.current?.click(); }}>
            {busy ? L("Uploading…", "Đang tải lên…") : L("Upload materials", "Tải tài liệu lên")}
          </Button>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            accept=".pdf,.docx,.pptx,.txt,.md"
            aria-label={L("Upload materials", "Tải tài liệu lên")}
            onChange={(e) => {
              const files = [...(e.target.files ?? [])];
              e.target.value = "";
              void send(files);
            }}
          />
        </div>
      </div>
      {notice.length > 0 && (
        <Alert tone="red">
          {notice.map((m, i) => (
            <div key={i}>{m}</div>
          ))}
        </Alert>
      )}
      {pollTimedOut && (
        <Alert action={<Button sm onClick={() => { polls.current = 0; setPollTimedOut(false); setRev((n) => n + 1); }}>{L("Refresh files", "Tải lại tệp")}</Button>}>
          {L("Processing is taking longer than expected. Stopped auto-checking — refresh to check again.", "Xử lý lâu hơn dự kiến. Đã tạm dừng tự kiểm tra — tải lại để xem trạng thái mới.")}
        </Alert>
      )}
      {error && (
        <Alert tone="red" action={<Button sm onClick={() => { setError(""); setRev((n) => n + 1); }}>{L("Refresh files", "Tải lại tệp")}</Button>}>
          {error}
        </Alert>
      )}
      {!inv ? (
        !error && (
          <div role="status" aria-label={L("Loading files…", "Đang tải tệp…")}>
            <Skeleton height={160} />
          </div>
        )
      ) : !inv.files.length ? (
        <Empty title={L("No materials yet", "Chưa có tài liệu")}>
          {L("Upload slides, notes or past exams. Pathly links each page to the right stage.", "Tải slide, ghi chú hoặc đề thi cũ lên. Pathly gắn từng trang vào đúng bước học.")}
        </Empty>
      ) : (
        <div className="lib-grid" aria-label={L("My materials", "Tài liệu của tôi")}>
          {inv.files.map((f) => {
            const [en, vi, tone] = STATUS[f.status] ?? [f.status, f.status, undefined];
            const stages = [...new Set(f.pages.flatMap((p) => p.links.filter((l) => !l.needs_review).map((l) => l.node_id)))].map(title).filter(Boolean);
            return (
              <div className="lib-row" key={f.name}>
                <div style={{ minWidth: 0 }}>
                  <b>{f.name}</b>
                  <div className="faint pl-meta">
                    {f.pages.length} {L(f.pages.length === 1 ? "page" : "pages", "trang")}
                    {f.exercise_count > 0 && ` · ${f.exercise_count} ${L("exercises", "bài tập")}`}
                    {stages.length > 0 && (
                      <>
                        {" · "}
                        {L("linked to", "gắn với")} <span className="wiki pl-wiki">{stages.slice(0, 3).join(", ")}</span>
                        {stages.length > 3 && ` +${stages.length - 3}`}
                      </>
                    )}
                  </div>
                </div>
                <div className="row" style={{ gap: 6, flexWrap: "nowrap", alignSelf: "start" }}>
                  <Chip tone={tone}>{L(en, vi)}</Chip>
                  <Button sm variant="ghost" onClick={() => setReading(f.pages[0]?.id)} disabled={!f.pages.length}>
                    {L("Read", "Đọc")}
                  </Button>
                  <Button sm variant="ghost" disabled={busy} onClick={() => { setReplace(f.name); input.current?.click(); }} aria-label={L(`Replace ${f.name}`, `Thay ${f.name}`)}>
                    {L("Replace", "Thay")}
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      )}
      {reading && <SourceReader courseId={id} sourceId={reading} onClose={() => setReading(undefined)} />}
    </>
  );
}

function Textbooks({ onCount }: { onCount: (n: number) => void }) {
  const L = useL();
  const { id, setPicked, courses } = useCoursePick();
  // Tagged with its course: useAsync keeps the previous course's books while the next one loads.
  const books = useAsync(id ? () => loadCourseBooks(id).then((r) => ({ id, ...r })) : null, [id]);
  const data = books.data?.id === id ? books.data : undefined;
  useEffect(() => {
    if (data) onCount(data.books.length);
  }, [data, onCount]);
  const course = courses.find((c) => c.id === id);
  if (!courses.length) return <Empty title={L("No courses yet", "Chưa có môn học")}>{L("Textbooks come from your syllabus.", "Sách giáo khoa lấy từ đề cương của bạn.")}</Empty>;
  return (
    <>
      <div className="row pl-bar">
        <CoursePicker id={id} onChange={setPicked} courses={courses} />
      </div>
      {books.error ? (
        <Alert tone="red" action={<Button sm onClick={books.reload}>{L("Retry", "Thử lại")}</Button>}>
          {books.error}
        </Alert>
      ) : !data ? (
        <div role="status" aria-label={L("Loading textbooks…", "Đang tải sách…")}>
          <Skeleton height={120} />
        </div>
      ) : !data.books.length ? (
        <Empty title={L("No textbooks in this syllabus", "Đề cương chưa có sách giáo khoa")} action={<Button href={href("syllabus", id)}>{L("Review syllabus", "Xem đề cương")}</Button>}>
          {L("Add them when you review the syllabus and they show up here.", "Thêm sách khi xem lại đề cương, sách sẽ hiện ở đây.")}
        </Empty>
      ) : (
        <div className="lib-grid" aria-label={L("Textbooks", "Sách giáo khoa")}>
          {data.books.map((b) => (
            <div className="lib-row" key={b.id}>
              <div style={{ minWidth: 0 }}>
                <b>{b.title}</b>
                <div className="faint pl-meta">
                  {[course?.code || course?.title, b.authors, b.required === true ? L("Required", "Bắt buộc") : b.required === false ? L("Recommended", "Tham khảo") : null]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
              </div>
              {b.source_page != null && <Chip tone="cite">{L(`Syllabus p.${b.source_page}`, `Đề cương tr.${b.source_page}`)}</Chip>}
            </div>
          ))}
        </div>
      )}
    </>
  );
}

/** The built-in Getting Started course (same lessons as the classic prepared Library). */
const LESSONS: [string, string, string, string][] = [
  ["Add your syllabus", "Thêm đề cương", "Open Courses. Upload PDF or DOCX, or paste syllabus text. Continue to review the extracted content.", "Mở Môn học. Tải PDF hoặc DOCX lên, hoặc dán nội dung đề cương. Tiếp tục để xem lại nội dung đã trích xuất."],
  ["Review before confirming", "Xem lại trước khi xác nhận", "Correct outcomes, weeks, assessments and textbooks. Open a page citation to check the source and resolve blocking warnings before confirming.", "Sửa chuẩn đầu ra, tuần học, bài kiểm tra và sách. Mở trích dẫn trang để kiểm tra nguồn và xử lý cảnh báo trước khi xác nhận."],
  ["Explore your roadmap", "Khám phá lộ trình", "Select a week to inspect topics and milestones. Use the graph to review or change the learning order.", "Chọn một tuần để xem chủ đề và cột mốc. Dùng đồ thị để xem hoặc đổi thứ tự học."],
  ["Plan your study time", "Lên lịch học", "Set your free time, then let Schedule place stages around your classes. Work that could not fit is shown too.", "Đặt thời gian rảnh, Lịch học sẽ xếp các bước học quanh giờ lên lớp. Phần chưa xếp được cũng được hiện ra."],
];

function Prepared() {
  const L = useL();
  const toast = useToast();
  const [enrolled, setEnrolled] = useState(readEnrollment);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const enrol = (next: boolean) => {
    try {
      writeEnrollment(next);
      setEnrolled(next);
      setError("");
      toast(next ? L("Getting Started enrolled.", "Đã đăng ký Bắt đầu với Pathly.") : L("Getting Started removed from Roadmap. It remains available in Library.", "Đã gỡ khỏi Lộ trình. Khoá học vẫn còn trong Thư viện."));
    } catch {
      setError(L("Could not save enrollment in this browser. Please enable site storage and retry.", "Không lưu được đăng ký trên trình duyệt này. Hãy bật lưu trữ trang và thử lại."));
    }
  };
  return (
    <>
      {error && <Alert tone="red">{error}</Alert>}
      <div className="grid g2">
        <div className="card">
          <div className="row between">
            <h3>{L("Getting Started", "Bắt đầu với Pathly")}</h3>
            {enrolled && <Chip tone="teal">{L("enrolled", "đã đăng ký")}</Chip>}
          </div>
          <p className="muted" style={{ fontSize: 13 }}>
            {L(`${LESSONS.length} short lessons on how Pathly works · verified`, `${LESSONS.length} bài ngắn về cách dùng Pathly · đã kiểm duyệt`)}
          </p>
          <div className="row">
            <Button sm variant={enrolled ? undefined : "primary"} onClick={() => enrol(!enrolled)}>
              {enrolled ? L("Leave", "Rời khoá") : L("Enrol", "Đăng ký")}
            </Button>
            <Button sm variant="ghost" onClick={() => setOpen(true)}>
              {L("View lessons", "Xem bài học")}
            </Button>
          </div>
        </div>
      </div>
      {open && (
        <Modal title={L("Getting Started", "Bắt đầu với Pathly")} onClose={() => setOpen(false)}>
          <div className="row between" style={{ marginBottom: 12 }}>
            <h3>{L("Getting Started", "Bắt đầu với Pathly")}</h3>
            <Button sm variant="ghost" onClick={() => setOpen(false)}>
              {L("Close", "Đóng")}
            </Button>
          </div>
          <ol className="stack pl-lessons">
            {LESSONS.map(([en, vi, ten, tvi]) => (
              <li key={en}>
                <b>{L(en, vi)}</b>
                <p className="muted">{L(ten, tvi)}</p>
              </li>
            ))}
          </ol>
        </Modal>
      )}
    </>
  );
}
