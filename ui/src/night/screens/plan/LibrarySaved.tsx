import { useEffect, useMemo, useState } from "react";
import { errorMessage } from "../../../api/backend";
import { editLibrary, replaceLibraryItem, savedKey, savedKind, type LibraryItem, type SourceState } from "../../../api/personalLibrary";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { Alert, Button, Chip, Empty, More, Seg, Skeleton, useToast } from "../../ui/kit";
import { domainOf, fetchSaved, latestRoadmaps, loadLibrary, recordLibraryOpen, uploadsFirst, type LibraryResult, type Resource } from "./api";
import { ResourceLink, SourceReader, useL, useOpenStage } from "./common";

const DONE = new Set(["done", "verified_passed", "self_marked"]);
type Status = "all" | "todo" | "done";
type Row = { kind: "res"; key: string; item: Resource } | { kind: "saved"; key: string; item: LibraryItem; studied: boolean };
export function LibrarySaved({
  onCount,
  prefetched,
}: {
  onCount?: (n: number) => void;
  prefetched?: { ids: string; data?: LibraryResult; legacy404?: boolean; loading: boolean; error: string | null; reload: () => void };
}) {
  const L = useL();
  const { courses, mode } = useApp();
  const toast = useToast();
  const [course, setCourse] = useState("");
  const [kind, setKind] = useState("");
  const [level, setLevel] = useState("");
  const [status, setStatus] = useState<Status>("all");
  const [q, setQ] = useState("");
  const [showHidden, setShowHidden] = useState(false);
  const [reading, setReading] = useState<{ courseId: string; sourceId: string; page?: number; track: boolean }>();
  const courseIds = (courses ?? []).map((c) => c.id);
  const courseTitle = (id: string) => courses?.find((c) => c.id === id)?.title ?? "";

  const unifiedKind = kind === "saved" ? null : kind;
  const isUnfilteredLib = !course && unifiedKind === "" && !level;
  const courseIdsKey = courseIds.join("|");
  const usePrefetched = Boolean(prefetched && isUnfilteredLib && !prefetched.legacy404);
  const prefetchedReady = usePrefetched && prefetched!.ids === courseIdsKey;
  // Tag each Library response with its query key so stale results from a prior filter never
  // overwrite the unfiltered base count while a new fetch is still in flight.
  const libKey =
    courses && unifiedKind !== null && !usePrefetched
      ? JSON.stringify([courseIds, course, unifiedKind, level])
      : null;
  const lib = useAsync(
    libKey
      ? () =>
          loadLibrary({ course, kind: unifiedKind!, level }, courseIds).then((data) => ({
            key: libKey,
            data,
          }))
      : null,
    [libKey],
  );
  const libData = usePrefetched ? (prefetchedReady ? prefetched!.data : undefined) : libKey && lib.data?.key === libKey ? lib.data.data : undefined;
  const libError = usePrefetched ? (prefetchedReady ? prefetched!.error : null) : libKey ? lib.error : null;
  const libReload = usePrefetched ? prefetched!.reload : lib.reload;
  const [baseLibCount, setBaseLibCount] = useState<number | null>(null);
  useEffect(() => {
    setBaseLibCount(null);
  }, [courses]);
  useEffect(() => {
    if (isUnfilteredLib && libData) setBaseLibCount(libData.items.length);
  }, [isUnfilteredLib, libData]);
  const saved = useAsync(() => fetchSaved(), []);
  const savedCourses = useMemo(() => [...new Set((saved.data ?? []).map((i) => i.course_id))].sort(), [saved.data]);
  const maps = useAsync(savedCourses.length ? () => latestRoadmaps(savedCourses) : null, [savedCourses.join(",")]);
  const track = mode === "live" && !libData?.legacy;

  const studied = (i: LibraryItem) => {
    const node = maps.data?.get(i.course_id)?.nodes.find((n) => n.id === i.node_id);
    return Boolean(node?.status && DONE.has(node.status));
  };

  const needle = q.trim().toLocaleLowerCase();
  const rows: Row[] = useMemo(() => {
    const res = uploadsFirst(
      (unifiedKind === null ? [] : (libData?.items ?? [])).filter(
        (i) =>
          (!course || i.course_id === course) &&
          (!unifiedKind || i.kind === unifiedKind) &&
          (!level || i.proficiency_level === level) &&
          i.title.toLocaleLowerCase().includes(needle) &&
          status !== "done",
      ),
    );
    // Saved sources keep their notes and pin/hide controls under "My materials" (uploaded pages)
    // and "External resources" (web links) too, not only under All (#412).
    const mine: Row[] = kind === "textbook" || level ? [] : (saved.data ?? [])
      .filter(
        (i) =>
          (!kind || kind === "saved" || savedKind(i) === kind) &&
          (showHidden || i.state !== "hidden") &&
          (!course || i.course_id === course) &&
          [i.title, i.note, i.node_title, i.course_title].join(" ").toLocaleLowerCase().includes(needle),
      )
      .map((item) => ({ kind: "saved" as const, key: savedKey(item), item, studied: studied(item) }))
      .filter((r) => status === "all" || (status === "done") === r.studied)
      .sort((a, b) => Number(b.item.state === "pinned") - Number(a.item.state === "pinned"));
    const uploads = res.filter((i) => i.kind === "user_material").map((item) => ({ kind: "res" as const, key: "r" + item.id, item }));
    const rest = res.filter((i) => i.kind !== "user_material").map((item) => ({ kind: "res" as const, key: "r" + item.id, item }));
    return [...uploads, ...mine, ...rest];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [libData, saved.data, maps.data, course, kind, unifiedKind, level, status, needle, showHidden]);
  const hiddenCount = (saved.data ?? []).filter((i) => i.state === "hidden").length;
  const visibleSaved = (saved.data ?? []).filter((i) => i.state !== "hidden").length;
  const total = (baseLibCount ?? libData?.items.length ?? 0) + visibleSaved;
  const ready = Boolean((baseLibCount !== null || libData) && saved.data);
  useEffect(() => {
    if (ready) onCount?.(total);
  }, [ready, total, onCount]);

  const replace = (next: LibraryItem) =>
    saved.setData((old) => replaceLibraryItem(old ?? [], next));

  const types: [string, string][] = [
    ["user_material", L("My materials", "Tài liệu của tôi")],
    ["textbook", L("Textbooks", "Sách giáo khoa")],
    ["external", L("External resources", "Nguồn ngoài")],
    ["saved", L("Saved from stages", "Đã lưu từ bước học")],
  ];
  const typeLabel = Object.fromEntries(types);
  const loading = (usePrefetched ? prefetched!.loading || (Boolean(courseIdsKey) && !prefetchedReady) : lib.loading && unifiedKind !== null) || saved.loading;

  return (
    <>
      <div className="filters" aria-label={L("Source filters", "Bộ lọc tài liệu")}>
        <input
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder={L("Search saved sources and notes", "Tìm tài liệu và ghi chú")}
          aria-label={L("Search resources", "Tìm tài liệu")}
        />
        {/* Only filters that can narrow anything: one course needs no course picker. */}
        {((courses?.length ?? 0) > 1 || course) && (
          <select value={course} onChange={(e) => setCourse(e.target.value)} aria-label={L("Course", "Môn học")}>
            <option value="">{L("All courses", "Tất cả môn học")}</option>
            {(courses ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.code || c.title}
              </option>
            ))}
          </select>
        )}
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label={L("Resource type", "Loại tài liệu")}>
          <option value="">{L("All types", "Tất cả loại")}</option>
          {types.map(([k, l]) => (
            <option key={k} value={k}>
              {l}
            </option>
          ))}
        </select>
        {/* The legacy Library cannot filter by level, so do not offer it there. */}
        {(!libData?.legacy || level) && (
          <select value={level} onChange={(e) => setLevel(e.target.value)} aria-label={L("Proficiency", "Trình độ")}>
            <option value="">{L("All levels", "Tất cả trình độ")}</option>
            <option value="basic">{L("Basic", "Cơ bản")}</option>
            <option value="intermediate">{L("Intermediate", "Trung bình")}</option>
            <option value="advanced">{L("Advanced", "Nâng cao")}</option>
          </select>
        )}
        <Seg
          label={L("Status", "Trạng thái")}
          value={status}
          onChange={setStatus}
          options={[
            ["all", L("All", "Tất cả")],
            ["todo", L("To study", "Cần học")],
            ["done", L("Studied", "Đã học")],
          ]}
        />
      </div>
      {libError && (
        <Alert tone="red" action={<Button sm onClick={libReload}>{L("Retry Library", "Thử lại Thư viện")}</Button>}>
          {libError}
        </Alert>
      )}
      {saved.error && (
        <Alert tone="red" action={<Button sm onClick={saved.reload}>{L("Retry", "Thử lại")}</Button>}>
          {saved.error}
        </Alert>
      )}
      {libData?.legacy && (
        <p className="faint pl-note" role="status">
          {level
            ? L("Level filtering requires the unified Library service.", "Lọc theo trình độ cần dịch vụ Thư viện mới.")
            : L("Showing your course files and the textbooks from saved syllabi.", "Đang hiện tệp của môn học và sách giáo khoa từ đề cương.")}
        </p>
      )}
      {loading && !rows.length ? (
        <div role="status" aria-label={L("Loading resources…", "Đang tải tài liệu…")}>
          <Skeleton height={220} />
        </div>
      ) : !rows.length ? (
        total || q || course || kind || level || status !== "all" ? (
          <Empty title={L("No saved source matches", "Không có tài liệu nào khớp bộ lọc")}>{L("Try another filter or search.", "Thử bộ lọc hoặc từ khoá khác.")}</Empty>
        ) : (
          <Empty title={L("Nothing saved yet", "Chưa lưu tài liệu nào")} action={<Button variant="primary" href={href("courses")}>{L("Open your roadmap", "Mở lộ trình")}</Button>}>
            {L("Pin a source on any stage and it shows up here. Uploads appear here too.", "Ghim tài liệu ở một bước học để thấy ở đây. Tài liệu bạn tải lên cũng hiện ở đây.")}
          </Empty>
        )
      ) : (
        <div className="lib-grid" aria-label={L("Saved sources", "Tài liệu đã lưu")}>
          {rows.map((r) =>
            r.kind === "res" ? (
              <ResourceRow
                key={r.key}
                item={r.item}
                course={courseTitle(r.item.course_id)}
                typeLabel={typeLabel[r.item.kind] ?? r.item.kind}
                track={track}
                onRead={() => setReading({ courseId: r.item.course_id, sourceId: r.item.id, track })}
              />
            ) : (
              <SavedRow
                key={r.key}
                item={r.item}
                studied={r.studied}
                onChange={(next, msg) => {
                  replace(next);
                  if (msg) toast(msg);
                }}
                onRead={() => setReading({ courseId: r.item.course_id, sourceId: r.item.source_key, page: r.item.page ?? undefined, track: false })}
              />
            ),
          )}
        </div>
      )}
      {hiddenCount > 0 && (
        <div className="row" style={{ justifyContent: "flex-end", marginTop: 10 }}>
          <Button sm variant="ghost" aria-pressed={showHidden} onClick={() => setShowHidden(!showHidden)}>
            {showHidden ? L("Hide hidden sources", "Ẩn tài liệu đã ẩn") : `${L("Show hidden sources", "Hiện tài liệu đã ẩn")} (${hiddenCount})`}
          </Button>
        </div>
      )}
      {reading && (
        <SourceReader
          courseId={reading.courseId}
          sourceId={reading.sourceId}
          page={reading.page}
          onRead={reading.track ? recordLibraryOpen : undefined}
          onClose={() => setReading(undefined)}
        />
      )}
    </>
  );
}

function ResourceRow({ item, course, typeLabel, track, onRead }: { item: Resource; course: string; typeLabel: string; track: boolean; onRead: () => void }) {
  const L = useL();
  const own = item.kind === "user_material";
  const domain = domainOf(item.url);
  const level = item.proficiency_level
    ? ({ basic: L("Basic", "Cơ bản"), intermediate: L("Intermediate", "Trung bình"), advanced: L("Advanced", "Nâng cao") } as Record<string, string>)[item.proficiency_level] ?? item.proficiency_level
    : null;
  return (
    <div className="lib-row" data-kind={item.kind}>
      <div style={{ minWidth: 0 }}>
        <div className="row" style={{ gap: 8 }}>
          <b>
            <ResourceLink item={item} track={track} />
          </b>
          {own && <Chip tone="teal">{L("your upload", "bạn tải lên")}</Chip>}
        </div>
        <div className="faint pl-meta">
          {[domain && <span key="d" className="domain">{domain}</span>, typeLabel, course, level, item.pages && `${item.pages} ${L(item.pages === 1 ? "page" : "pages", "trang")}`]
            .filter(Boolean)
            .map((x, i) => (
              <span key={i}>
                {i > 0 && " · "}
                {x}
              </span>
            ))}
        </div>
      </div>
      <div className="row lib-actions">
        {item.source_page != null && <Chip tone="cite">{L(`Syllabus p.${item.source_page}`, `Đề cương tr.${item.source_page}`)}</Chip>}
        {own && (
          <Button sm onClick={onRead}>
            {L("Read material", "Đọc tài liệu")}
          </Button>
        )}
      </div>
    </div>
  );
}

function SavedRow({
  item,
  studied,
  onChange,
  onRead,
}: {
  item: LibraryItem;
  studied: boolean;
  onChange: (next: LibraryItem, message?: string) => void;
  onRead: () => void;
}) {
  const L = useL();
  const openStage = useOpenStage();
  const [note, setNote] = useState(item.note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(change: { state?: SourceState; note?: string }, message?: string) {
    setBusy(true);
    setError("");
    try {
      await editLibrary(item.node_id, item.source_key, change);
      onChange({ ...item, ...change }, message);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  const domain = domainOf(item.url);
  const dirty = note.trim() !== item.note;
  return (
    <div className={`lib-row${item.state === "hidden" ? " pl-hidden" : ""}`} aria-busy={busy || undefined}>
      <div style={{ minWidth: 0 }}>
        <div className="row" style={{ gap: 8 }}>
          <b>
            <ResourceLink item={{ id: item.source_key, title: item.title, url: item.url }} track={false} />
          </b>
          {item.state === "pinned" && <Chip tone="lav">{L("pinned", "đã ghim")}</Chip>}
          {item.state === "hidden" && <Chip>{L("hidden", "đã ẩn")}</Chip>}
        </div>
        <div className="faint pl-meta">
          {domain ? <span className="domain">{domain}</span> : <span>{item.page != null ? L(`page ${item.page}`, `trang ${item.page}`) : L("saved", "đã lưu")}</span>}
          {" · "}
          {item.course_title}
          {" · "}
          <a className="wiki pl-wiki" href={href("stage", item.node_id)} onClick={(e) => {
            e.preventDefault();
            void openStage(item.node_id, item.course_id).catch((err) => setError(errorMessage(err)));
          }}>
            {item.node_title}
          </a>
        </div>
        <textarea
          className="note pl-notefield"
          rows={1}
          maxLength={2000}
          value={note}
          placeholder={L("Add a note…", "Thêm ghi chú…")}
          aria-label={L(`Notes for ${item.title} in this stage`, `Ghi chú cho ${item.title}`)}
          disabled={busy}
          onChange={(e) => setNote(e.target.value)}
          onBlur={() => dirty && void save({ note: note.trim() }, L("Note saved.", "Đã lưu ghi chú."))}
        />
        {error && (
          <p role="alert" className="pl-err">
            {error}
          </p>
        )}
      </div>
      <div className="row lib-actions">
        {studied ? <Chip tone="teal">✓ {L("Studied", "Đã học")}</Chip> : null}
        {item.page != null && (
          <Button sm variant="ghost" onClick={onRead}>
            {L(`Read page ${item.page}`, `Đọc trang ${item.page}`)}
          </Button>
        )}
        <More
          label={L(`More actions for ${item.title}`, `Thao tác khác cho ${item.title}`)}
          items={[
            { label: item.state === "pinned" ? L("Unpin", "Bỏ ghim") : L("Pin source", "Ghim tài liệu"), disabled: busy, run: () => void save({ state: item.state === "pinned" ? "none" : "pinned" }) },
            {
              label: item.state === "hidden" ? L("Show again", "Hiện lại") : L("Hide from stage", "Ẩn khỏi bước học"),
              disabled: busy,
              run: () =>
                void save(
                  { state: item.state === "hidden" ? "none" : "hidden" },
                  item.state === "hidden" ? L("Shown again.", "Đã hiện lại.") : L("Hidden. It won’t be suggested for that stage again.", "Đã ẩn. Tài liệu này sẽ không được gợi ý cho bước học đó nữa."),
                ),
            },
            { label: L("Open stage", "Mở bước học"), run: () => void openStage(item.node_id, item.course_id).catch((err) => setError(errorMessage(err))) },
          ]}
        />
      </div>
    </div>
  );
}
