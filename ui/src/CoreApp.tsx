import "./pages/course-setup/study-companion.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClient, type CompanionMode, type User } from "./api";
import { authenticate } from "./api/account";
import { session } from "./api/backend";
import { courseServiceFor } from "./api/courses";
import { CourseLibrary, type OwnedCourse } from "./pages/CourseLibrary";
import { AuthScreen } from "./components/AuthScreen";
import { Mina } from "./components/Mina";
import { MinaPreferences } from "./components/MinaPreferences";
import { Modal } from "./components/Modal";
import { Shell } from "./components/Shell";
import { AppearancePicker } from "./features/appearance/AppearancePicker";
import { pageLabels, useHashPage, type Page } from "./navigation";
import { CatalogHealthPanel } from "./pages/CatalogHealthPanel";
import { CostsPage } from "./pages/CostsPage";
import { AdminCatalogPage } from "./pages/AdminCatalogPage";
import { TodayPage } from "./pages/TodayPage";
import { CoreJourney, forgetSyllabusDrafts } from "./pages/CoreJourney";
import { MyMaterials } from "./pages/MyMaterials";
import { CoursesPage } from "./pages/CoursesPage";
import { WeeklyReminder } from "./components/WeeklyReminder";
import { LearningGuide } from "./components/LearningGuide";
import { MinaChat } from "./pages/MinaChat";
import { ResourceLibrary } from "./pages/ResourceLibrary";
import { CourseProgress } from "./pages/CourseProgress";
import Workspace from "./Workspace";

const schedule: [string, string] = [
  pageLabels.Schedule,
  "Tasks, free time and study sessions planned around your week.",
];
// Pages served by the live app.
const headings: Partial<Record<Page, [string, string]>> = {
  Home: [
    pageLabels.Home,
    "Due stages, FSRS reviews, and upcoming exams for today.",
  ],
  Library: ["", ""],
  Roadmap: ["", ""],
  Schedule: schedule,
  Sources: [
    pageLabels.Sources,
    "Course files, textbooks and saved learning resources.",
  ],
  Workspace: schedule,
  Companion: ["Mina", ""],
  // Admins only, opened at #costs; the backend refuses everyone else.
  Costs: [
    pageLabels.Costs,
    "What resource searches spend, per roadmap step and provider.",
  ],
  // Admin catalog review queue (Issue #104)
  Catalog: [
    pageLabels.Catalog,
    "Catalog source and topic-tag review queue for administrators.",
  ],
};
const available = Object.keys(headings) as Page[];

/** The app on the real backend (VITE_BACKEND_MODE=api). It never imports src/demo. */
export default function CoreApp({ mock = false, sample = false, switchSample }: { mock?: boolean; sample?: boolean; switchSample?: () => void }) {
  const [token, setToken] = useState(() => session.get() || null);
  const [companionMode, setCompanionMode] = useState<CompanionMode | null>(null);
  const [k12, setK12] = useState(false);
  const [page, go] = useHashPage("Library", available);
  const [settings, setSettings] = useState(false);
  const [selectedCourse, setSelectedCourse] = useState<OwnedCourse | null>(
    () => {
      const id = new URLSearchParams(location.search).get("course");
      return id ? { id, title: "Selected course", level: "" } : null;
    },
  );
  const [showCourses, setShowCourses] = useState(
    !new URLSearchParams(location.search).has("course") &&
      !new URLSearchParams(location.search).has("kg_roadmap"),
  );
  const [uploadVisible, setUploadVisible] = useState(false);
  const [libraryRevision, refreshLibrary] = useState(0);
  const selectedId = useRef(selectedCourse?.id || null);
  const [journeyVersion, setJourneyVersion] = useState(0);
  const [resumeSyllabus, setResumeSyllabus] = useState(true);
  const selectCourse = (
    course: OwnedCourse,
    roadmapId?: string,
    resume = false,
  ) => {
    const url = new URL(location.href);
    for (const key of [...url.searchParams.keys()])
      if (key.startsWith("kg_")) url.searchParams.delete(key);
    url.searchParams.set("course", course.id);
    if (roadmapId) url.searchParams.set("kg_roadmap", roadmapId);
    history.replaceState(null, "", url);
    selectedId.current = course.id;
    setUploadVisible(false);
    setSelectedCourse(course);
    setShowCourses(false);
    setResumeSyllabus(resume);
    setJourneyVersion((v) => v + 1);
  };
  function openCourse(course: OwnedCourse, roadmapId?: string, resume = false) {
    selectCourse(course, roadmapId, resume);
    go(roadmapId ? "Roadmap" : "Library");
  };

  useEffect(() => {
    if (mock) return;
    const restoreCourse = () => {
      const query = new URLSearchParams(location.search);
      const id = query.get("course");
      if (id === selectedId.current) return;
      selectedId.current = id;
      setUploadVisible(false);
      setSelectedCourse(
        id ? { id, title: "Selected course", level: "" } : null,
      );
      setShowCourses(!id && !query.has("kg_roadmap"));
      setResumeSyllabus(true);
      setJourneyVersion((v) => v + 1);
    };
    window.addEventListener("popstate", restoreCourse);
    return () => window.removeEventListener("popstate", restoreCourse);
  }, [mock]);

  useEffect(() => {
    if (mock || !token) return;
    let active = true;
    void new ApiClient(token).request<User>("/api/v1/me")
      .then(({ companion_mode, account_level }) => {
        if (active) setK12(account_level === "k12");
        if (active) setCompanionMode(companion_mode ?? "buddy");
      })
      .catch(() => {
        if (active) setCompanionMode(null);
      });
    return () => { active = false; };
  }, [mock, token]);

  const signOut = useCallback(() => {
    if (sample && switchSample) {
      setSettings(false);
      switchSample();
      return;
    }
    session.clear();
    forgetSyllabusDrafts();
    const url = new URL(location.href);
    url.search = "";
    history.replaceState(null, "", url);
    selectedId.current = null;
    setUploadVisible(false);
    setSelectedCourse(null);
    setShowCourses(true);
    setJourneyVersion((v) => v + 1);
    setSettings(false);
    setCompanionMode(null);
    setK12(false);
    setToken(null);
  }, [sample, switchSample]);
  if (!token && !mock && !sample)
    return <AuthScreen onAuth={setToken} authenticate={authenticate} />;

  const [title, subtitle] = k12 && page === "Sources"
    ? ["Thư viện", "Tài liệu môn học, sách giáo khoa và nguồn đã lưu."]
    : k12 && page === "Schedule"
      ? ["Lịch học", "Tiến độ, việc hôm nay và lịch học trong tuần."]
      : headings[page]!;
  return (
    <Shell
      page={page}
      home="Library"
      go={go}
      title={title}
      subtitle={subtitle}
      course={`StudyCompanion / ${page === "Companion" ? "Mina" : pageLabels[page]}`}
      status={sample ? "Recorded sample data" : mock ? "UI preview" : "Live data"}
      onSettings={() => setSettings(true)}
      overlays={
        settings && (
          <Modal title="Settings" onClose={() => setSettings(false)}>
            {token && !mock && !sample && (
              <MinaPreferences
                key={token}
                token={token}
                onUnauthorized={signOut}
                onProfileChange={(profile) => setCompanionMode(profile.companion_mode)}
              />
            )}
            <AppearancePicker />
            {!mock && !sample && (
              <>
                <hr />
                <button
                  className="button"
                  type="button"
                  onClick={signOut}
                >
                  Sign out
                </button>
              </>
            )}
          </Modal>
        )
      }
    >
      {switchSample && (
        <div className="core-actions">
          <button onClick={switchSample}>
            {sample
              ? "Return to syllabus preview"
              : "Explore recorded sample course"}
          </button>
          {sample && (
            <button onClick={() => go("Home")}>Today's reviews</button>
          )}
        </div>
      )}
      {!mock && page !== "Schedule" && page !== "Workspace" && page !== "Companion" && <WeeklyReminder open={()=>go("Schedule")} />}
      {!mock && page === "Library" && (
        <>
          {selectedCourse && (
            <div className="core-actions">
              <strong>{selectedCourse.title}</strong>
              <button
                aria-expanded={showCourses}
                onClick={() => setShowCourses(!showCourses)}
              >
                {showCourses ? "Hide course list" : "Switch course"}
              </button>
            </div>
          )}
          {!selectedCourse && !showCourses && (
            <button onClick={() => setShowCourses(true)}>
              Course list
            </button>
          )}
          {!selectedCourse && <LearningGuide step={1} />}
          {showCourses && <CourseLibrary onOpen={openCourse} />}
        </>
      )}
      {(mock ||
        page === "Roadmap" ||
        selectedCourse ||
        new URLSearchParams(location.search).has("kg_roadmap")) && (
        <CoreJourney
          key={journeyVersion}
          page={page}
          go={go}
          mock={mock}
          courseId={selectedCourse?.id}
          courseTitle={selectedCourse?.title}
          onOpenCourse={openCourse}
          resumeSyllabus={resumeSyllabus}
        />
      )}
      {page === "Home" && <TodayPage go={go} livePlan={!mock} />}
      {page === "Sources" && <ResourceLibrary key={token ?? "preview"} initialCourse={selectedCourse?.id}
        preview={mock} sample={sample} k12={k12} revision={libraryRevision} uploadOpen={uploadVisible} go={go} showUpload={course => {
          if (course && course.id !== selectedCourse?.id) selectCourse(course, undefined, true);
          setUploadVisible(Boolean(course));
        }} />}
      {mock && page === "Schedule" && <CourseProgress preview k12={k12} />}
      {/* The sample preview has no backend for slides or the calendar. */}
      {!mock && (
        <>
          {/* Kept mounted so uploads and concept edits survive switching pages. */}
          {selectedCourse && (
            <div hidden={page !== "Library" && !(page === "Sources" && uploadVisible)} key={selectedCourse.id}>
              {page === "Sources" && <h3>{selectedCourse.title}</h3>}
              <MyMaterials courseId={selectedCourse.id} readOnly={sample} onUploaded={() => refreshLibrary(n => n + 1)} />
            </div>
          )}
          {selectedCourse && (
            <div hidden={page !== "Library"} key={"concepts-" + selectedCourse.id}>
              {!sample && <CoursesPage
                course={selectedCourse.title}
                service={courseServiceFor(selectedCourse.id)}
              />}
            </div>
          )}
          {(page === "Schedule" || page === "Workspace") && token && <Workspace token={token} onUnauthorized={signOut} go={go} sample={sample} k12={k12}
            openMina={companionMode && companionMode !== "off" ? () => go("Companion") : undefined} />}
          {page === "Companion" && token && (
            <MinaChat
              key={token}
              token={token}
              onUnauthorized={signOut}
              onProfileChange={(profile) => setCompanionMode(profile.companion_mode)}
              onNavigate={go}
              onOpenSettings={() => setSettings(true)}
            />
          )}
          {token && companionMode && companionMode !== "off" && !settings && page !== "Companion" && page !== "Workspace" &&
            <Mina onOpen={() => go("Companion")} />}
        </>
      )}

      {page === "Costs" && (
        <>
          <CostsPage />
          <CatalogHealthPanel />
        </>
      )}
      {page === "Catalog" && <AdminCatalogPage />}
    </Shell>
  );
}
