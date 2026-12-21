import "./preview";
import "./plan.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../../../api/backend";
import { fileInventory, jobStatuses, rememberJob, type Inventory } from "../../../api/courseFiles";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Chip, Empty, Head, Modal, Skeleton, Tabs, useToast } from "../../ui/kit";
import { BUILTIN_PREPARED_ID, countMaterials, enrollPreparedCourse, fetchPreparedCourses, leavePreparedCourse, loadCourseBooks, uploadMaterial, type PreparedCourse } from "./api";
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
  const onPrepared = useCallback((n: number) => count("prepared")(n), [count]);
  // Every tab shows its count from the start, as in the design: all courses are counted up front
  // (the tabs open as an overview); a tab that loads its own list then keeps its count current.
  const { courses } = useApp();
  const ids = (courses ?? []).map((c) => c.id).join("|");
  useEffect(() => {
    if (!ids) return;
    let live = true;
    const keep = (t: Tab) => (n: number) => live && setCounts((c) => (c[t] === undefined ? { ...c, [t]: n } : c));
    const each = ids.split("|");
    Promise.all(each.map((id) => countMaterials(id))).then((ns) => keep("mine")(sum(ns)), () => undefined);
    Promise.all(each.map((id) => loadCourseBooks(id))).then((rs) => keep("books")(sum(rs.map((r) => r.books.length))), () => undefined);
    return () => {
      live = false;
    };
  }, [ids]);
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
        {tab === "prepared" && <Prepared onCount={onPrepared} />}
      </div>
    </>
  );
}

const sum = (ns: number[]) => ns.reduce((a, b) => a + b, 0);
type PickCourse = { id: string; title: string; code?: string | null };
const courseName = (c: PickCourse) => (c.code && !c.title.includes(c.code) ? `${c.code} · ${c.title}` : c.title);

/** Pick one course; with several, "" (the default) is the all-courses overview. */
function useCoursePick() {
  const { courses } = useApp();
  const [picked, setPicked] = useState("");
  const list = courses ?? [];
  const id = list.some((c) => c.id === picked) ? picked : list.length === 1 ? list[0].id : "";
  return { id, all: !id && list.length > 1, setPicked, courses: list };
}

function CoursePicker({ id, onChange, courses }: { id: string; onChange: (id: string) => void; courses: PickCourse[] }) {
  const L = useL();
  if (courses.length < 2) return null;
  return (
    <select value={id} onChange={(e) => onChange(e.target.value)} aria-label={L("Course", "Môn học")}>
      <option value="">{L("All courses", "Tất cả môn học")}</option>
      {courses.map((c) => (
        <option key={c.id} value={c.id}>
          {courseName(c)}
        </option>
      ))}
    </select>
  );
}

/** My materials across all courses: one row per course; opening one shows its files and uploads. */
function MaterialsOverview({ courses, onPick, onCount }: { courses: PickCourse[]; onPick: (id: string) => void; onCount: (n: number) => void }) {
  const L = useL();
  const ids = courses.map((c) => c.id).join("|");
  const counts = useAsync(() => Promise.all(courses.map((c) => countMaterials(c.id))), [ids]);
  useEffect(() => {
    if (counts.data) onCount(sum(counts.data));
  }, [counts.data, onCount]);
  return (
    <>
      <div className="row between pl-bar">
        <CoursePicker id="" onChange={onPick} courses={courses} />
        <span className="faint" style={{ fontSize: 12.5 }}>
          {L("Open a course to see or upload its files.", "Mở một môn học để xem hoặc tải tệp lên.")}
        </span>
      </div>
      {counts.error && (
        <Alert tone="red" action={<Button sm onClick={counts.reload}>{L("Retry", "Thử lại")}</Button>}>
          {counts.error}
        </Alert>
      )}
      <div className="lib-grid" aria-label={L("My materials", "Tài liệu của tôi")}>
        {courses.map((c, i) => {
          const n = counts.data?.[i];
          return (
            <div className="lib-row" key={c.id}>
              <div style={{ minWidth: 0 }}>
                <b>{courseName(c)}</b>
                <div className="faint pl-meta">{n === undefined ? "…" : `${n} ${L(n === 1 ? "file" : "files", "tệp")}`}</div>
              </div>
              <Button sm variant="ghost" onClick={() => onPick(c.id)} aria-label={L(`Open ${courseName(c)}`, `Mở ${courseName(c)}`)}>
                {L("Open", "Mở")}
              </Button>
            </div>
          );
        })}
      </div>
    </>
  );
}

/** Textbooks of every course, grouped by course. */
function BooksOverview({ courses, onPick, onCount }: { courses: PickCourse[]; onPick: (id: string) => void; onCount: (n: number) => void }) {
  const L = useL();
  const ids = courses.map((c) => c.id).join("|");
  const all = useAsync(() => Promise.all(courses.map((c) => loadCourseBooks(c.id))), [ids]);
  useEffect(() => {
    if (all.data) onCount(sum(all.data.map((r) => r.books.length)));
  }, [all.data, onCount]);
  return (
    <>
      <div className="row pl-bar">
        <CoursePicker id="" onChange={onPick} courses={courses} />
      </div>
      {all.error ? (
        <Alert tone="red" action={<Button sm onClick={all.reload}>{L("Retry", "Thử lại")}</Button>}>
          {all.error}
        </Alert>
      ) : !all.data ? (
        <div role="status" aria-label={L("Loading textbooks…", "Đang tải sách…")}>
          <Skeleton height={120} />
        </div>
      ) : (
        courses.map((c, i) => (
          <section key={c.id} aria-label={courseName(c)}>
            <div className="row between pl-bar">
              <b>{courseName(c)}</b>
              <Button sm variant="ghost" onClick={() => onPick(c.id)}>
                {L("Open", "Mở")}
              </Button>
            </div>
            {all.data![i].books.length ? (
              <div className="lib-grid">
                {all.data![i].books.map((b) => (
                  <div className="lib-row" key={b.id}>
                    <div style={{ minWidth: 0 }}>
                      <b>{b.title}</b>
                      {b.authors && <div className="faint pl-meta">{b.authors}</div>}
                    </div>
                    {b.source_page != null && <Chip tone="cite">{L(`Syllabus p.${b.source_page}`, `Đề cương tr.${b.source_page}`)}</Chip>}
                  </div>
                ))}
              </div>
            ) : (
              <p className="faint pl-meta">{L("No textbooks in this syllabus.", "Đề cương chưa có sách giáo khoa.")}</p>
            )}
          </section>
        ))
      )}
    </>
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

const pending = (status?: string | null) => status === "running" || status === "queued";
/** About two minutes at one poll every 3 s, like a stage's source search (useStageSources). */
const MAX_POLLS = 40;

const STATUS: Record<string, [string, string, "teal" | "amber" | "red" | undefined]> = {
  uploaded: ["Uploaded", "Đã tải lên", undefined],
  queued: ["Queued", "Đang chờ", "amber"],
  running: ["Processing", "Đang xử lý", "amber"],
  done: ["Indexed", "Đã lập chỉ mục", "teal"],
  failed: ["Processing failed", "Xử lý lỗi", "red"],
  awaiting_roadmap: ["Waiting for a roadmap", "Chờ lộ trình", "amber"],
};

function MyMaterials({ onCount }: { onCount: (n: number) => void }) {
  const L = useL();
  const toast = useToast();
  const { id, all, setPicked, courses } = useCoursePick();
  const path = "/courses/" + encodeURIComponent(id);
  // The inventory is tagged with its course so a stale one never vouches for another course's filenames.
  const [loaded, setLoaded] = useState<{ path: string; data: Inventory }>();
  const inv = loaded?.path === path ? loaded.data : undefined;
  const [error, setError] = useState("");
  /** Messages from the last upload batch (rejected picks, failures, scan warnings). */
  const [notice, setNotice] = useState<string[]>([]);
  const [rev, setRev] = useState(0);
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState<string>();
  const [replace, setReplace] = useState<string>();
  const [matKind, setMatKind] = useState<"" | ApiMaterialKind>("");
  const input = useRef<HTMLInputElement>(null);
  const loads = useRef(0);
  /** Job polls since the last course pick, upload or refresh; stops at MAX_POLLS. */
  const polls = useRef(0);
  const [stalled, setStalled] = useState(false);
  const refresh = () => {
    polls.current = 0;
    setStalled(false);
    setRev((n) => n + 1);
  };

  useEffect(() => {
    setNotice([]);
    polls.current = 0;
    setStalled(false);
  }, [path]);
  useEffect(() => {
    if (!id) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = ++loads.current;
    setError("");
    fileInventory(path)
      .then((data) => {
        if (!active || load !== loads.current) return;
        setLoaded({ path, data });
        onCount(data.files.length);
        // While a file is processing, poll only its job; re-read the whole list once it ends.
        const busy = data.files.filter((f) => pending(f.status)).map((f) => f.name);
        const poll = () => {
          if (polls.current >= MAX_POLLS) return setStalled(true);
          timer = setTimeout(async () => {
            polls.current++;
            const now = await jobStatuses(path).catch(() => null);
            if (!active || load !== loads.current) return;
            if (now === null || busy.some((name) => now[name] === null || pending(now[name]))) poll();
            else setRev((n) => n + 1);
          }, 3000);
        };
        if (busy.length) poll();
      })
      .catch((e) => active && setError(errorMessage(e, L("Could not load your files.", "Không tải được tệp của bạn."))));
    return () => {
      active = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, rev]);
  useEffect(() => setLoaded(undefined), [id]);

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
    if (sent) refresh();
  }

  if (!courses.length)
    return (
      <Empty title={L("No courses yet", "Chưa có môn học")} action={<Button variant="primary" href={href("upload")}>{L("Add a course", "Thêm môn học")}</Button>}>
        {L("Upload a syllabus first, then add your slides and notes here.", "Hãy tải đề cương lên trước, rồi thêm slide và ghi chú ở đây.")}
      </Empty>
    );
  if (all) return <MaterialsOverview courses={courses} onPick={setPicked} onCount={onCount} />;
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
            accept=".pdf,.docx,.pptx,.txt"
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
      {error && (
        <Alert tone="red" action={<Button sm onClick={() => { setError(""); refresh(); }}>{L("Refresh files", "Tải lại tệp")}</Button>}>
          {error}
        </Alert>
      )}
      {stalled && (
        <Alert action={<Button sm onClick={refresh}>{L("Refresh files", "Tải lại tệp")}</Button>}>
          {L("Some files are still processing. Refresh later to see where their pages went.", "Một số tệp vẫn đang xử lý. Hãy tải lại sau để xem các trang được gắn vào đâu.")}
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
  const { id, all, setPicked, courses } = useCoursePick();
  // Tagged with its course: useAsync keeps the previous course's books while the next one loads.
  const books = useAsync(id ? () => loadCourseBooks(id).then((r) => ({ id, ...r })) : null, [id]);
  const data = books.data?.id === id ? books.data : undefined;
  useEffect(() => {
    if (data) onCount(data.books.length);
  }, [data, onCount]);
  const course = courses.find((c) => c.id === id);
  if (!courses.length) return <Empty title={L("No courses yet", "Chưa có môn học")}>{L("Textbooks come from your syllabus.", "Sách giáo khoa lấy từ đề cương của bạn.")}</Empty>;
  if (all) return <BooksOverview courses={courses} onPick={setPicked} onCount={onCount} />;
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

function Prepared({ onCount }: { onCount: (n: number) => void }) {
  const L = useL();
  const toast = useToast();
  const prepared = useAsync(() => fetchPreparedCourses(), []);
  const [openId, setOpenId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (prepared.data) onCount(prepared.data.length);
  }, [prepared.data, onCount]);

  const displayTitle = (c: PreparedCourse) =>
    c.id === BUILTIN_PREPARED_ID ? L("Getting Started", "Bắt đầu với Pathly") : c.title;

  const displayLessons = (c: PreparedCourse) =>
    c.id === BUILTIN_PREPARED_ID
      ? LESSONS.map(([en, vi, ten, tvi]) => ({ title: L(en, vi), text: L(ten, tvi) }))
      : c.lessons;

  async function toggle(c: PreparedCourse) {
    const next = !c.enrolled;
    setBusyId(c.id);
    setError("");
    try {
      const updated = next ? await enrollPreparedCourse(c.id) : await leavePreparedCourse(c.id);
      prepared.setData((prev) => (prev ? prev.map((item) => (item.id === c.id ? updated : item)) : prev));
      const title = displayTitle(updated);
      toast(
        updated.enrolled
          ? L(`${title} enrolled.`, `Đã đăng ký ${title}.`)
          : L(`You left ${title}. You can enrol again here.`, `Bạn đã rời ${title}. Bạn có thể đăng ký lại tại đây.`),
      );
    } catch (e) {
      setError(errorMessage(e, L("Could not update enrollment.", "Không cập nhật được trạng thái đăng ký.")));
    } finally {
      setBusyId(null);
    }
  }

  if (prepared.error)
    return (
      <Alert tone="red" action={<Button sm onClick={prepared.reload}>{L("Retry", "Thử lại")}</Button>}>
        {prepared.error}
      </Alert>
    );
  if (!prepared.data)
    return (
      <div role="status" aria-label={L("Loading prepared courses…", "Đang tải khoá học có sẵn…")}>
        <Skeleton height={120} />
      </div>
    );
  if (!prepared.data.length)
    return <Empty title={L("No prepared courses available", "Chưa có khoá học có sẵn")} />;

  const active = prepared.data.find((c) => c.id === openId) ?? null;
  return (
    <>
      {error && <Alert tone="red">{error}</Alert>}
      <div className="grid g2">
        {prepared.data.map((c) => {
          const title = displayTitle(c);
          const lessons = displayLessons(c);
          const busy = busyId === c.id;
          return (
            <div className="card" key={c.id}>
              <div className="row between">
                <h3>{title}</h3>
                {c.enrolled && <Chip tone="teal">{L("enrolled", "đã đăng ký")}</Chip>}
              </div>
              <p className="muted" style={{ fontSize: 13 }}>
                {L(`${lessons.length} short lessons on how Pathly works · verified`, `${lessons.length} bài ngắn về cách dùng Pathly · đã kiểm duyệt`)}
              </p>
              <div className="row">
                <Button sm variant={c.enrolled ? undefined : "primary"} disabled={busy} onClick={() => void toggle(c)}>
                  {c.enrolled ? L("Leave", "Rời khoá") : L("Enrol", "Đăng ký")}
                </Button>
                <Button sm variant="ghost" onClick={() => setOpenId(c.id)}>
                  {L("View lessons", "Xem bài học")}
                </Button>
              </div>
            </div>
          );
        })}
      </div>
      {active && (
        <Modal title={displayTitle(active)} onClose={() => setOpenId(null)}>
          <div className="row between" style={{ marginBottom: 12 }}>
            <h3>{displayTitle(active)}</h3>
            <Button sm variant="ghost" onClick={() => setOpenId(null)}>
              {L("Close", "Đóng")}
            </Button>
          </div>
          <ol className="stack pl-lessons">
            {displayLessons(active).map((lesson) => (
              <li key={lesson.title}>
                <b>{lesson.title}</b>
                <p className="muted">{lesson.text}</p>
              </li>
            ))}
          </ol>
        </Modal>
      )}
    </>
  );
}
