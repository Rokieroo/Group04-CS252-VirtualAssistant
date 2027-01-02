import "./preview";
import "./plan.css";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { BackendError, call, errorMessage } from "../../../api/backend";
import { fileInventory, jobStatuses, rememberJob, type Inventory } from "../../../api/courseFiles";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Chip, Empty, Head, Modal, Skeleton, Tabs, useToast } from "../../ui/kit";
import { BUILTIN_PREPARED_ID, countMaterials, enrollPreparedCourse, fetchPreparedCourses, leavePreparedCourse, loadCourseBooks, uploadMaterial, type Book, type CourseBooksEntry, type LibraryResult, type PreparedCourse, type Resource } from "./api";
import { ResourceLink, SourceReader, useL } from "./common";
import { LibrarySaved } from "./LibrarySaved";
import { guessKind, toApiMaterialKind, type ApiMaterialKind } from "../program/model";
import { unreadableNote, unreadablePages, useLabels } from "../stage/labels";

type Tab = "saved" | "mine" | "books" | "prepared";
const TABS: Tab[] = ["saved", "mine", "books", "prepared"];
const hasOwn = (obj: object, key: string) => Object.prototype.hasOwnProperty.call(obj, key);

type OverviewMaterialsState = {
  ids: string;
  byCourse: Record<string, number>;
  failed: Record<string, boolean>;
  loading: boolean;
  error: string | null;
};

type OverviewBooksState = {
  ids: string;
  byCourse: Record<string, CourseBooksEntry>;
  loading: boolean;
  error: string | null;
};

export type OverviewLibState = {
  ids: string;
  data?: LibraryResult;
  legacy404?: boolean;
  loading: boolean;
  error: string | null;
};

function sumKnown(map: Record<string, number>, courses: { id: string }[]): number | undefined {
  let seen = false;
  let total = 0;
  for (const c of courses) {
    if (hasOwn(map, c.id)) {
      total += map[c.id];
      seen = true;
    }
  }
  return seen ? total : undefined;
}

/** Library (#340): saved sources, the learner's uploads, syllabus textbooks and prepared courses. */
export default function Library({ arg }: { arg?: string }) {
  const L = useL();
  const LRef = useRef(L);
  LRef.current = L;
  useCrumb([L("Library", "Thư viện")]);
  const [tab, setTab] = useState<Tab>(TABS.includes(arg as Tab) ? (arg as Tab) : "saved");
  const [counts, setCounts] = useState<Partial<Record<"saved" | "prepared", number>>>({ prepared: 1 });
  const onSaved = useCallback((n: number) => setCounts((c) => (c.saved === n ? c : { ...c, saved: n })), []);
  const onPrepared = useCallback((n: number) => setCounts((c) => (c.prepared === n ? c : { ...c, prepared: n })), []);

  // Every tab shows its count from the start, as in the design: all courses are counted up front
  // via batch GET /library calls; single-course views update only their own course's slot.
  const { courses } = useApp();
  const courseList = courses ?? [];
  const ids = courseList.map((c) => c.id).join("|");
  const idsRef = useRef(ids);
  idsRef.current = ids;

  const [libState, setLibState] = useState<OverviewLibState>({
    ids: "",
    loading: false,
    error: null,
  });
  const [materialsState, setMaterialsState] = useState<OverviewMaterialsState>({
    ids: "",
    byCourse: {},
    failed: {},
    loading: false,
    error: null,
  });
  const [booksState, setBooksState] = useState<OverviewBooksState>({
    ids: "",
    byCourse: {},
    loading: false,
    error: null,
  });

  const overviewReqRef = useRef(0);
  const matReqRef = useRef(0);
  const bookReqRef = useRef(0);
  const editedMineRef = useRef(new Set<string>());
  const editedBooksRef = useRef(new Set<string>());

  const loadLegacyMaterials = useCallback((targetIds: string, replace = false) => {
    const req = ++matReqRef.current;
    const each = targetIds.split("|");
    const valid = new Set(each);
    setMaterialsState((prev) => {
      if (replace) return { ids: targetIds, byCourse: {}, failed: {}, loading: true, error: null };
      const byCourse: Record<string, number> = {};
      for (const [k, v] of Object.entries(prev.byCourse)) if (valid.has(k)) byCourse[k] = v;
      return { ids: targetIds, byCourse, failed: {}, loading: true, error: null };
    });
    Promise.allSettled(each.map((id) => countMaterials(id))).then((results) => {
      if (req !== matReqRef.current || targetIds !== idsRef.current) return;
      setMaterialsState((prev) => {
        const byCourse: Record<string, number> = {};
        const failed: Record<string, boolean> = {};
        results.forEach((res, i) => {
          const id = each[i];
          if (!replace && editedMineRef.current.has(id) && hasOwn(prev.byCourse, id)) {
            byCourse[id] = prev.byCourse[id];
            return;
          }
          if (res.status === "fulfilled") byCourse[id] = res.value;
          else failed[id] = true;
        });
        return { ids: targetIds, byCourse, failed, loading: false, error: null };
      });
    });
  }, []);

  const loadLegacyBooks = useCallback((targetIds: string, replace = false) => {
    const req = ++bookReqRef.current;
    const each = targetIds.split("|");
    const valid = new Set(each);
    setBooksState((prev) => {
      if (replace) return { ids: targetIds, byCourse: {}, loading: true, error: null };
      const byCourse: Record<string, CourseBooksEntry> = {};
      for (const [k, v] of Object.entries(prev.byCourse)) if (valid.has(k)) byCourse[k] = v;
      return { ids: targetIds, byCourse, loading: true, error: null };
    });
    Promise.allSettled(each.map((id) => loadCourseBooks(id))).then((results) => {
      if (req !== bookReqRef.current || targetIds !== idsRef.current) return;
      setBooksState((prev) => {
        const byCourse: Record<string, CourseBooksEntry> = {};
        results.forEach((res, i) => {
          const id = each[i];
          if (!replace && editedBooksRef.current.has(id) && hasOwn(prev.byCourse, id)) {
            byCourse[id] = prev.byCourse[id];
            return;
          }
          if (res.status === "fulfilled") byCourse[id] = { books: res.value.books, fromSyllabus: res.value.fromSyllabus };
          else byCourse[id] = { books: [], fromSyllabus: false, failed: true };
        });
        return { ids: targetIds, byCourse, loading: false, error: null };
      });
    });
  }, []);

  const loadOverview = useCallback(
    (targetIds: string, replace = false) => {
      const req = ++overviewReqRef.current;
      ++matReqRef.current;
      ++bookReqRef.current;
      if (replace) {
        editedMineRef.current.clear();
        editedBooksRef.current.clear();
      }
      if (!targetIds) {
        editedMineRef.current.clear();
        editedBooksRef.current.clear();
        setLibState({ ids: "", loading: false, error: null });
        setMaterialsState({ ids: "", byCourse: {}, failed: {}, loading: false, error: null });
        setBooksState({ ids: "", byCourse: {}, loading: false, error: null });
        return;
      }
      const each = targetIds.split("|");
      const valid = new Set(each);
      setLibState((prev) => ({ ids: targetIds, data: replace ? undefined : prev.ids === targetIds ? prev.data : undefined, loading: true, error: null }));
      setMaterialsState((prev) => {
        if (replace) return { ids: targetIds, byCourse: {}, failed: {}, loading: true, error: null };
        const byCourse: Record<string, number> = {};
        for (const [k, v] of Object.entries(prev.byCourse)) if (valid.has(k)) byCourse[k] = v;
        return { ids: targetIds, byCourse, failed: {}, loading: true, error: null };
      });
      setBooksState((prev) => {
        if (replace) return { ids: targetIds, byCourse: {}, loading: true, error: null };
        const byCourse: Record<string, CourseBooksEntry> = {};
        for (const [k, v] of Object.entries(prev.byCourse)) if (valid.has(k)) byCourse[k] = v;
        return { ids: targetIds, byCourse, loading: true, error: null };
      });
      // `.catch` (not a second `.then` argument) so a bad payload thrown below reaches the error branch.
      call<{ items: (Resource & Book)[] }>("/library")
        .then((result) => {
          if (req !== overviewReqRef.current || targetIds !== idsRef.current) return;
          if (!Array.isArray(result.items)) throw new Error("Resource catalog unavailable.");
          const matCounts: Record<string, number> = {};
          const booksByCourse: Record<string, CourseBooksEntry> = {};
          for (const id of each) {
            matCounts[id] = 0;
            booksByCourse[id] = { books: [], fromSyllabus: false };
          }
          for (const item of result.items) {
            if (item.kind === "user_material" && hasOwn(matCounts, item.course_id)) matCounts[item.course_id] += 1;
            else if (item.kind === "textbook" && item.course_id && hasOwn(booksByCourse, item.course_id)) booksByCourse[item.course_id].books.push(item);
          }
          setLibState({ ids: targetIds, data: { items: result.items, legacy: false }, loading: false, error: null });
          setMaterialsState((prev) => {
            const byCourse: Record<string, number> = {};
            for (const id of each) {
              byCourse[id] = !replace && editedMineRef.current.has(id) && hasOwn(prev.byCourse, id) ? prev.byCourse[id] : matCounts[id];
            }
            return { ids: targetIds, byCourse, failed: {}, loading: false, error: null };
          });
          setBooksState((prev) => {
            const byCourse: Record<string, CourseBooksEntry> = {};
            for (const id of each) {
              byCourse[id] = !replace && editedBooksRef.current.has(id) && hasOwn(prev.byCourse, id) ? prev.byCourse[id] : booksByCourse[id];
            }
            return { ids: targetIds, byCourse, loading: false, error: null };
          });
        })
        .catch((e: unknown) => {
          if (req !== overviewReqRef.current || targetIds !== idsRef.current) return;
          if (e instanceof BackendError && e.status === 404) {
            setLibState({ ids: targetIds, legacy404: true, loading: false, error: null });
            loadLegacyMaterials(targetIds, replace);
            loadLegacyBooks(targetIds, replace);
            return;
          }
          setLibState({ ids: targetIds, loading: false, error: errorMessage(e, LRef.current("Could not load Library.", "Không tải được Thư viện.")) });
          setMaterialsState((prev) => {
            const byCourse: Record<string, number> = {};
            if (!replace) {
              for (const id of each) {
                if (editedMineRef.current.has(id) && hasOwn(prev.byCourse, id)) byCourse[id] = prev.byCourse[id];
              }
            }
            return {
              ids: targetIds,
              byCourse,
              failed: {},
              loading: false,
              error: errorMessage(e, LRef.current("Could not load your files.", "Không tải được tệp của bạn.")),
            };
          });
          setBooksState((prev) => {
            const byCourse: Record<string, CourseBooksEntry> = {};
            if (!replace) {
              for (const id of each) {
                if (editedBooksRef.current.has(id) && hasOwn(prev.byCourse, id)) byCourse[id] = prev.byCourse[id];
              }
            }
            return {
              ids: targetIds,
              byCourse,
              loading: false,
              error: errorMessage(e, LRef.current("Could not load textbooks.", "Không tải được sách giáo khoa.")),
            };
          });
        });
    },
    [loadLegacyMaterials, loadLegacyBooks],
  );

  useEffect(() => {
    const valid = new Set(ids ? ids.split("|") : []);
    for (const k of [...editedMineRef.current]) if (!valid.has(k)) editedMineRef.current.delete(k);
    for (const k of [...editedBooksRef.current]) if (!valid.has(k)) editedBooksRef.current.delete(k);
    loadOverview(ids, false);
  }, [ids, loadOverview]);

  const onMineCourseCount = useCallback((courseId: string, n: number) => {
    const currentIds = idsRef.current;
    if (!currentIds || !currentIds.split("|").includes(courseId)) return;
    editedMineRef.current.add(courseId);
    setMaterialsState((prev) => {
      if (prev.ids !== currentIds) return prev;
      if (prev.byCourse[courseId] === n && !prev.failed[courseId]) return prev;
      const failed = { ...prev.failed };
      delete failed[courseId];
      return { ...prev, byCourse: { ...prev.byCourse, [courseId]: n }, failed };
    });
  }, []);

  const onBooksCourseCount = useCallback((courseId: string, n: number, books?: Book[], fromSyllabus?: boolean) => {
    const currentIds = idsRef.current;
    if (!currentIds || !currentIds.split("|").includes(courseId)) return;
    editedBooksRef.current.add(courseId);
    setBooksState((prev) => {
      if (prev.ids !== currentIds) return prev;
      const existing = prev.byCourse[courseId];
      if (!books && existing && existing.books.length === n && !existing.failed) return prev;
      return {
        ...prev,
        byCourse: {
          ...prev.byCourse,
          [courseId]: {
            books: books ?? existing?.books ?? [],
            fromSyllabus: fromSyllabus ?? existing?.fromSyllabus ?? false,
          },
        },
      };
    });
  }, []);

  const reloadOverview = useCallback(() => loadOverview(idsRef.current, true), [loadOverview]);
  const reloadMaterials = useCallback(() => {
    if (libState.legacy404) {
      editedMineRef.current.clear();
      loadLegacyMaterials(idsRef.current, true);
    } else {
      loadOverview(idsRef.current, true);
    }
  }, [libState.legacy404, loadLegacyMaterials, loadOverview]);
  const reloadBooks = useCallback(() => {
    if (libState.legacy404) {
      editedBooksRef.current.clear();
      loadLegacyBooks(idsRef.current, true);
    } else {
      loadOverview(idsRef.current, true);
    }
  }, [libState.legacy404, loadLegacyBooks, loadOverview]);

  const mineCount = ids && materialsState.ids === ids ? sumKnown(materialsState.byCourse, courseList) : undefined;
  const booksCount =
    ids && booksState.ids === ids
      ? sumKnown(
          Object.fromEntries(
            Object.entries(booksState.byCourse)
              .filter(([, entry]) => !entry.failed)
              .map(([cid, entry]) => [cid, entry.books.length]),
          ),
          courseList,
        )
      : undefined;

  return (
    <>
      <Head title={L("Library", "Thư viện")} sub={L("Everything you saved, uploaded or enrolled in.", "Mọi tài liệu bạn đã lưu, tải lên hoặc đăng ký.")} />
      <Tabs
        label={L("Library sections", "Các mục thư viện")}
        value={tab}
        onChange={setTab}
        tabs={[
          ["saved", L("Saved", "Đã lưu"), counts.saved],
          ["mine", L("My materials", "Tài liệu của tôi"), mineCount],
          ["books", L("Textbooks", "Sách giáo khoa"), booksCount],
          ["prepared", L("Prepared courses", "Khoá học có sẵn"), counts.prepared],
        ]}
      />
      <div role="tabpanel">
        {tab === "saved" && <LibrarySaved onCount={onSaved} prefetched={{ ...libState, reload: reloadOverview }} />}
        {tab === "mine" && <MyMaterials overview={materialsState} onReloadOverview={reloadMaterials} onCourseCount={onMineCourseCount} />}
        {tab === "books" && <Textbooks overview={booksState} onReloadOverview={reloadBooks} onCourseCount={onBooksCourseCount} />}
        {tab === "prepared" && <Prepared onCount={onPrepared} />}
      </div>
    </>
  );
}

type PickCourse = { id: string; title: string; code?: string | null };
const courseName = (c: PickCourse) => (c.code && !c.title.includes(c.code) ? `${c.code} · ${c.title}` : c.title);

function BookRow({ book, fromSyllabus, courseLabel }: { book: Book; fromSyllabus: boolean; courseLabel?: string | null }) {
  const L = useL();
  const meta = [
    courseLabel,
    book.authors,
    book.required === true ? L("Required", "Bắt buộc") : book.required === false ? L("Recommended", "Tham khảo") : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="lib-row">
      <div style={{ minWidth: 0 }}>
        <b>
          <ResourceLink item={book} track={!fromSyllabus} />
        </b>
        {meta && <div className="faint pl-meta">{meta}</div>}
      </div>
      {book.source_page != null && <Chip tone="cite">{L(`Syllabus p.${book.source_page}`, `Đề cương tr.${book.source_page}`)}</Chip>}
    </div>
  );
}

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
function MaterialsOverview({
  courses,
  overview,
  onReload,
  onPick,
}: {
  courses: PickCourse[];
  overview: OverviewMaterialsState;
  onReload: () => void;
  onPick: (id: string) => void;
}) {
  const L = useL();
  const ids = courses.map((c) => c.id).join("|");
  const current = overview.ids === ids ? overview : undefined;
  return (
    <>
      <div className="row between pl-bar">
        <CoursePicker id="" onChange={onPick} courses={courses} />
        <span className="faint" style={{ fontSize: 12.5 }}>
          {L("Open a course to see or upload its files.", "Mở một môn học để xem hoặc tải tệp lên.")}
        </span>
      </div>
      {current?.error && (
        <Alert tone="red" action={<Button sm onClick={onReload}>{L("Retry", "Thử lại")}</Button>}>
          {current.error}
        </Alert>
      )}
      <div className="lib-grid" aria-label={L("My materials", "Tài liệu của tôi")}>
        {courses.map((c) => {
          const failed = Boolean(current?.failed[c.id]);
          const n = current && hasOwn(current.byCourse, c.id) ? current.byCourse[c.id] : undefined;
          return (
            <div className="lib-row" key={c.id}>
              <div style={{ minWidth: 0 }}>
                <b>{courseName(c)}</b>
                {failed ? (
                  <div className="pl-err">{L("Could not load file count.", "Không tải được số tệp.")}</div>
                ) : (
                  <div className="faint pl-meta">{n === undefined ? "…" : `${n} ${L(n === 1 ? "file" : "files", "tệp")}`}</div>
                )}
              </div>
              <div className="row lib-actions">
                {failed && (
                  <Button sm onClick={onReload}>
                    {L("Retry", "Thử lại")}
                  </Button>
                )}
                <Button sm variant="ghost" onClick={() => onPick(c.id)} aria-label={L(`Open ${courseName(c)}`, `Mở ${courseName(c)}`)}>
                  {L("Open", "Mở")}
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

/** Textbooks of every course, grouped by course. */
function BooksOverview({
  courses,
  overview,
  onReload,
  onPick,
}: {
  courses: PickCourse[];
  overview: OverviewBooksState;
  onReload: () => void;
  onPick: (id: string) => void;
}) {
  const L = useL();
  const idPrefix = useId();
  const ids = courses.map((c) => c.id).join("|");
  const current = overview.ids === ids ? overview : undefined;
  const anyLoaded = current ? courses.some((c) => hasOwn(current.byCourse, c.id)) : false;
  return (
    <>
      <div className="row pl-bar">
        <CoursePicker id="" onChange={onPick} courses={courses} />
      </div>
      {current?.error ? (
        <Alert tone="red" action={<Button sm onClick={onReload}>{L("Retry", "Thử lại")}</Button>}>
          {current.error}
        </Alert>
      ) : !current || (current.loading && !anyLoaded) ? (
        <div role="status" aria-label={L("Loading textbooks…", "Đang tải sách…")}>
          <Skeleton height={120} />
        </div>
      ) : (
        courses.map((c, idx) => {
          const headingId = `${idPrefix}-books-${idx}`;
          const entry = hasOwn(current.byCourse, c.id) ? current.byCourse[c.id] : undefined;
          return (
            <section key={c.id} className="pl-book-section" aria-labelledby={headingId}>
              <div className="row between pl-bar">
                <h2 id={headingId} className="pl-book-heading">
                  {courseName(c)}
                </h2>
                <Button sm variant="ghost" onClick={() => onPick(c.id)} aria-label={L(`Open ${courseName(c)}`, `Mở ${courseName(c)}`)}>
                  {L("Open", "Mở")}
                </Button>
              </div>
              {!entry ? (
                <div role="status" aria-label={L("Loading textbooks…", "Đang tải sách…")}>
                  <Skeleton height={64} />
                </div>
              ) : entry.failed ? (
                <Alert tone="red" action={<Button sm onClick={onReload}>{L("Retry", "Thử lại")}</Button>}>
                  {L("Could not load textbooks for this course.", "Không tải được sách giáo khoa của môn này.")}
                </Alert>
              ) : entry.books.length ? (
                <div className="lib-grid">
                  {entry.books.map((b) => (
                    <BookRow key={b.id} book={b} fromSyllabus={entry.fromSyllabus} />
                  ))}
                </div>
              ) : (
                <p className="faint pl-meta">{L("No textbooks in this syllabus.", "Đề cương chưa có sách giáo khoa.")}</p>
              )}
            </section>
          );
        })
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

function MyMaterials({
  overview,
  onReloadOverview,
  onCourseCount,
}: {
  overview: OverviewMaterialsState;
  onReloadOverview: () => void;
  onCourseCount: (courseId: string, n: number) => void;
}) {
  const L = useL();
  const labels = useLabels();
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
  /** False once the learner has left this page; an upload can still be running then. */
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);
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
        onCourseCount(id, data.files.length);
        // While a file is processing, poll only its job; re-read the whole list once it ends.
        const busy = data.files.filter((f) => pending(f.status)).map((f) => f.file_name);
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
      .catch((e) => active && load === loads.current && setError(errorMessage(e, L("Could not load your files.", "Không tải được tệp của bạn."))));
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
    setBusy(true);
    try {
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
        sent = true;
        try {
          const effectiveKind = matKind || toApiMaterialKind(guessKind(name));
          const res = await uploadMaterial(id, file, name, effectiveKind);
          rememberJob(path, key, res.mapping_job_id);
          toast(res.unchanged ? labels.unchanged(key) : L("Uploaded. Pathly is indexing it page by page.", "Đã tải lên. Pathly đang lập chỉ mục từng trang."));
          const bad = unreadablePages(res);
          if (bad) msgs.push(unreadableNote({ [res.file_name || key]: bad }, labels));
        } catch (e) {
          msgs.push(errorMessage(e, L("Upload failed. Check the file and retry.", "Tải lên thất bại. Kiểm tra tệp và thử lại.")));
        }
      }
    } finally {
      setBusy(false);
    }
    setReplace(undefined);
    setNotice(msgs);
    // The alert above is gone with the page, so say it where the learner is now (#285).
    if (!here.current && msgs.length) toast(msgs.join(" "));
    if (sent) refresh();
  }

  if (!courses.length)
    return (
      <Empty title={L("No courses yet", "Chưa có môn học")} action={<Button variant="primary" href={href("upload")}>{L("Add a course", "Thêm môn học")}</Button>}>
        {L("Upload a syllabus first, then add your slides and notes here.", "Hãy tải đề cương lên trước, rồi thêm slide và ghi chú ở đây.")}
      </Empty>
    );
  if (all) return <MaterialsOverview courses={courses} overview={overview} onReload={onReloadOverview} onPick={setPicked} />;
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
            disabled={busy}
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
            const stages = f.stages.filter((s) => s.status === "attached").map((s) => s.title);
            return (
              <div className="lib-row" key={f.file_name}>
                <div style={{ minWidth: 0 }}>
                  <b>{f.file_name}</b>
                  <div className="faint pl-meta">
                    {f.pages} {L(f.pages === 1 ? "page" : "pages", "trang")}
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
                  <Button sm variant="ghost" onClick={() => setReading(f.source_id)}>
                    {L("Read", "Đọc")}
                  </Button>
                  <Button sm variant="ghost" disabled={busy} onClick={() => { setReplace(f.file_name); input.current?.click(); }} aria-label={L(`Replace ${f.file_name}`, `Thay ${f.file_name}`)}>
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

function Textbooks({
  overview,
  onReloadOverview,
  onCourseCount,
}: {
  overview: OverviewBooksState;
  onReloadOverview: () => void;
  onCourseCount: (courseId: string, n: number, books?: Book[], fromSyllabus?: boolean) => void;
}) {
  const L = useL();
  const { id, all, setPicked, courses } = useCoursePick();
  // Tagged with its course: useAsync keeps the previous course's books while the next one loads.
  const books = useAsync(id ? () => loadCourseBooks(id).then((r) => ({ id, ...r })) : null, [id]);
  const data = books.data?.id === id ? books.data : undefined;
  useEffect(() => {
    if (data) onCourseCount(data.id, data.books.length, data.books, data.fromSyllabus);
  }, [data, onCourseCount]);
  const course = courses.find((c) => c.id === id);
  if (!courses.length) return <Empty title={L("No courses yet", "Chưa có môn học")}>{L("Textbooks come from your syllabus.", "Sách giáo khoa lấy từ đề cương của bạn.")}</Empty>;
  if (all) return <BooksOverview courses={courses} overview={overview} onReload={onReloadOverview} onPick={setPicked} />;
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
            <BookRow key={b.id} book={b} fromSyllabus={data.fromSyllabus} courseLabel={course?.code || course?.title} />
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
