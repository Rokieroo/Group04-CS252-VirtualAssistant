import { LibraryLink, recordLibraryOpen } from "./LibraryLink";
import { SourcePageDialog } from "./course-setup/SourcePageDialog";
import { useEffect, useRef, useState } from "react";
import { BackendError, call, errorMessage } from "../api/backend";
import { fetchSavedSyllabus } from "../api/syllabus";
import type { OwnedCourse } from "./CourseLibrary";
import fixture from "../demo-data/pathly-v1-mock.json";
import { SourcesPage } from "./SourcesPage";
import type { Page } from "../navigation";
import "./study-tabs.css";

type Resource = {
  id: string;
  course_id: string;
  kind: string;
  title: string;
  proficiency_level?: string | null;
  url?: string | null;
  pages?: number | null;
  source_page?: number | null;
};
const kinds: Record<string, string> = {
  user_material: "My materials",
  textbook: "Textbooks",
  external: "External resources",
};
type Props = {
  initialCourse?: string;
  onCourseChange?: (id: string | undefined) => void;
  k12?: boolean;
  preview: boolean;
  sample: boolean;
  revision: number;
  uploadOpen?: boolean;
  go: (page: Page) => void;
  showUpload: (course: OwnedCourse | null) => void;
};

async function legacyResources(
  courseId: string,
  kind: string,
): Promise<Resource[]> {
  const base = "/courses/" + encodeURIComponent(courseId);
  const items: Resource[] = [];
  if (!kind || kind === "user_material") {
    const pages = await call<{ id: string; file_name: string; kind: string }[]>(
      base + "/sources",
    );
    const files = new Map<string, Resource>();
    for (const page of pages) {
      if (page.kind !== "material") continue;
      const current = files.get(page.file_name);
      if (current) current.pages = (current.pages ?? 0) + 1;
      else
        files.set(page.file_name, {
          id: page.id,
          title: page.file_name,
          kind: "user_material",
          course_id: courseId,
          pages: 1,
        });
    }
    items.push(...files.values());
  }
  if (!kind || kind === "textbook") {
    try {
      const syllabus = await fetchSavedSyllabus(courseId);
      items.push(
        ...syllabus.textbooks.map((book, i) => ({
          id: "book-" + i,
          course_id: courseId,
          kind: "textbook",
          title: book.title,
          source_page: book.source_page,
        })),
      );
    } catch (error) {
      if (!(error instanceof BackendError && error.status === 404)) throw error;
    }
  }
  return items;
}

export function ResourceLibrary({
  initialCourse,
  onCourseChange,
  k12 = false,
  preview,
  sample,
  revision,
  uploadOpen = false,
  go,
  showUpload,
}: Props) {
  const labels: Record<string, string> = k12
    ? {
        user_material: "Tài liệu của tôi",
        textbook: "Sách giáo khoa",
        external: "Nguồn ngoài",
      }
    : kinds;
  const [reading, setReading] = useState<{ item: Resource; track: boolean }>();
  const [courses, setCourses] = useState<OwnedCourse[]>([]);
  const [course, setCourse] = useState(initialCourse ?? "");
  useEffect(() => {
    onCourseChange?.(course || undefined);
  }, [course, onCourseChange]);
  const prevInitial = useRef(initialCourse);
  const [kind, setKind] = useState("");
  const [level, setLevel] = useState("");
  const [search, setSearch] = useState("");
  const [items, setItems] = useState<Resource[]>();
  const [legacy, setLegacy] = useState(false);
  const [error, setError] = useState("");
  const [courseError, setCourseError] = useState("");
  const [retry, refresh] = useState(0);
  useEffect(() => {
    if (prevInitial.current === initialCourse) return;
    prevInitial.current = initialCourse;
    setCourse(initialCourse ?? "");
  }, [initialCourse]);
  useEffect(() => {
    let active = true;
    setCourseError("");
    const list = preview
      ? Promise.resolve(
          Object.values(fixture.course_workspaces).map((w) => ({
            id: w.course_info.id,
            title: w.course_info.title,
            level: "",
          })),
        )
      : call<OwnedCourse[]>("/courses");
    void list
      .then((result) => {
        if (active) setCourses(result);
      })
      .catch((e) => {
        if (active) setCourseError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [preview, retry]);

  useEffect(() => {
    let active = true;
    setItems(undefined);
    setLegacy(false);
    setError("");
    const query = new URLSearchParams();
    if (course) query.set("course_id", course);
    if (kind) query.set("kind", kind);
    if (level) query.set("level", level);
    const request = preview
      ? Promise.resolve({ items: fixture.library.items })
      : call<{ items: Resource[] }>(
          `/library${query.size ? "?" + query : ""}`,
        ).catch(async (error) => {
          if (
            !(error instanceof BackendError && error.status === 404) ||
            !active
          )
            throw error;
          setLegacy(true);
          return {
            items: course && !level ? await legacyResources(course, kind) : [],
          };
        });
    void request
      .then((result) => {
        if (!active) return;
        if (!Array.isArray(result.items))
          throw new Error("Resource catalog unavailable.");
        setItems(result.items);
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [preview, course, kind, level, revision, retry]);

  const selected = courses.find((c) => c.id === course);
  const visible = items?.filter(
    (item) =>
      (!course || item.course_id === course) &&
      (!kind || item.kind === kind) &&
      (!level || item.proficiency_level === level) &&
      item.title
        .toLocaleLowerCase()
        .includes(search.trim().toLocaleLowerCase()),
  );
  // Keep uploads first on older servers too. Preserve the API's access ranking within each tier.
  const ranked = (visible ?? []).sort((a, b) =>
    Number(b.kind === "user_material") - Number(a.kind === "user_material"));
  const groups: Resource[][] = [];
  for (const item of ranked) {
    const previous = groups[groups.length - 1];
    if (previous && previous[0].kind === item.kind) previous.push(item);
    else groups.push([item]);
  }

  return (
    <section className="card resource-library" aria-label="Course resources">
      {preview && <small>Sample course resources</small>}
      <div className="library-filters">
        <label>
          {k12 ? "Môn học" : "Course"}
          <select
            value={course}
            onChange={(e) => {
              setCourse(e.target.value);
              showUpload(null);
            }}
          >
            <option value="">{k12 ? "Tất cả môn học" : "All courses"}</option>
            {courses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          {k12 ? "Loại tài liệu" : "Resource type"}
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">{k12 ? "Tất cả loại" : "All types"}</option>
            {Object.entries(labels).map(([id, title]) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </select>
        </label>
        <label>
          {k12 ? "Trình độ" : "Proficiency"}
          <select value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="">{k12 ? "Tất cả trình độ" : "All levels"}</option>
            <option value="basic">{k12 ? "Cơ bản" : "Basic"}</option>
            <option value="intermediate">
              {k12 ? "Trung bình" : "Intermediate"}
            </option>
            <option value="advanced">{k12 ? "Nâng cao" : "Advanced"}</option>
          </select>
        </label>
        <label>
          {k12 ? "Tìm tài liệu" : "Search resources"}
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
      </div>
      {!preview && !sample && (
        <div className="core-actions">
          <button
            type="button"
            className="button"
            disabled={!selected}
            onClick={() => selected && showUpload(uploadOpen ? null : selected)}
          >
            {uploadOpen
              ? k12
                ? "Ẩn khung tải tài liệu"
                : "Hide uploader"
              : k12
                ? "Tải lên hoặc quản lý tài liệu"
                : "Upload or manage materials"}
          </button>
          {!selected && (
            <small>
              {k12
                ? "Chọn một môn học để tải tài liệu lên."
                : "Choose a course to upload a file."}
            </small>
          )}
        </div>
      )}
      {(courseError || error) && (
        <p role="alert">
          {courseError || error}{" "}
          <button type="button" onClick={() => refresh((n) => n + 1)}>
            {k12 ? "Thử lại Thư viện" : "Retry Library"}
          </button>
        </p>
      )}
      {!items && !error && <p role="status">Loading resources…</p>}
      {legacy && (
        <p role="status">
          {level
            ? "Level filtering requires the unified Library service."
            : course
              ? "Showing available course files and saved syllabus resources."
              : "Choose a course to see its files and textbooks on this server."}
        </p>
      )}
      {!legacy && visible?.length === 0 && (
        <p>
          {k12
            ? "Không có tài liệu nào khớp bộ lọc."
            : "No resources match these filters."}
        </p>
      )}
      {legacy && course && !level && visible?.length === 0 && (
        <p>
          {k12
            ? "Chưa có tài liệu hoặc sách giáo khoa nào cho môn học này."
            : "No uploaded files or textbooks found for this course yet."}
        </p>
      )}
      {reading && (
        <SourcePageDialog k12={k12} courseId={reading.item.course_id} sourceId={reading.item.id}
          onRead={reading.track ? recordLibraryOpen : undefined}
          onClose={() => setReading(undefined)} />
      )}
      {groups.map(group => {
        const first = group[0];
        return (
          <section key={first.id}>
            <h2>{labels[first.kind] ?? first.kind}</h2>
            {group.map((item) => (
              <article key={item.id}>
                <strong>
                  <LibraryLink item={item} track={!sample && !preview && !legacy} />
                </strong>
                {item.kind === "user_material" && !preview && !sample && (
                  <button type="button" className="button"
                    onClick={() => setReading({ item, track: !legacy })}>
                    {k12 ? "Đọc tài liệu" : "Read material"}
                  </button>
                )}
                <small>
                  {[
                    courses.find((c) => c.id === item.course_id)?.title,
                    item.proficiency_level,
                    item.pages && `${item.pages} pages`,
                    item.source_page && `Page ${item.source_page}`,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
              </article>
            ))}
          </section>
        );
      })}
      {!preview && !level && (!kind || kind === "external" || kind === "user_material") && (
        <SourcesPage go={go} live courseId={course} titleSearch={search} resourceKind={kind} />
      )}
    </section>
  );
}
