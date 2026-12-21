import "./pages/course-setup/study-companion.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClient, uiLanguage, type CompanionMode, type User } from "./api";
import { authenticate } from "./api/account";
import { session, SESSION_ENDED } from "./api/backend";
import { courseServiceFor } from "./api/courses";
import { CourseWorkspaceView, workspaceSamples, WorkspaceBooks } from "./pages/CourseWorkspaceView";
import { CourseLibrary, type OwnedCourse } from "./pages/CourseLibrary";
import { AuthScreen } from "./components/AuthScreen";
import { MinaPanel, type MinaContext } from "./features/mina/MinaPanel";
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
  Chat: ["Mina", ""],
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
  // A failed /me leaves companionMode null; #chat then offers a retry instead of a blank page.
  const [profileFailed, setProfileFailed] = useState(false);
  const [profileAttempt, retryProfile] = useState(0);
  const [page, go] = useHashPage("Library", available);
  const [settings, setSettings] = useState(false);
  const [selectedCourse, setSelectedCourse] = useState<OwnedCourse | null>(
    () => {
      const query = new URLSearchParams(location.search);
      const id = query.get("course_detail") ?? query.get("course");
      return id ? { id, title: "Selected course", level: "" } : null;
    },
  );
  const [showCourses, setShowCourses] = useState(
    !new URLSearchParams(location.search).has("course") &&
      !new URLSearchParams(location.search).has("kg_roadmap"),
  );
  const [uploadVisible, setUploadVisible] = useState(false);
  const [libraryRevision, refreshLibrary] = useState(0);
  const [detailId, setDetailId] = useState(() => new URLSearchParams(location.search).get("course_detail"));
  const [mina, setMina] = useState<MinaContext | null>(null);
  const [minaMinimized, setMinaMinimized] = useState(false);
  const [libraryCourse, setLibraryCourse] = useState<string>();
  const [booksFor, setBooksFor] = useState<string | null>(null);
  // A kg_roadmap link restores a roadmap without a selected course; its owner is the context.
  const [journeyCourse, setJourneyCourse] = useState<string>();
  // Full-screen chat keeps the course it was opened from, and returns to that page
  // with the Sources view (course textbooks or the Library's course) it had.
  const [chatFrom, setChatFrom] = useState<{
    page: Page; course?: string; booksFor?: string | null; libraryCourse?: string;
  }>({ page: "Library" });
  // The Library's course to reopen after #chat ("" is all courses); null opens the workspace course.
  const [restoreLibrary, setRestoreLibrary] = useState<string | null>(null);
  // Expanding to #chat or collapsing back is the same conversation: keep its node and topic.
  const keepMinaContext = useRef(false);
  const minaCourse = page === "Chat" ? chatFrom.course
    : page === "Roadmap" ? detailId ?? selectedCourse?.id ?? journeyCourse
    : page === "Sources" ? booksFor ?? libraryCourse
    : page === "Library" && !showCourses ? selectedCourse?.id : undefined;
  // Keep the conversation mounted, but drop stale course hints on navigation.
  useEffect(() => {
    if (keepMinaContext.current) {
      keepMinaContext.current = false;
      return;
    }
    setMina(current => (current && Object.keys(current).length > 0 ? {} : current));
  }, [page, detailId, minaCourse]);
  const [minaRevision, refreshMina] = useState(0);
  const updateMode = useCallback((profile: User) => {
    setCompanionMode(profile.companion_mode);
    setAccountLevel(profile.account_level);
    setProfileLanguage(profile.language ?? null);
    if (profile.companion_mode === "off") setMina(null);
  }, []);
  const promptRequests = useRef(0);
  const openMina = (context: MinaContext = {}) => {
    setMinaMinimized(false);
    setMina(context.prompt ? { ...context, requestId: ++promptRequests.current } : context);
  };
  useEffect(() => {
    // Old #companion links open the full-screen chat.
    if (page === "Companion") go("Chat");
    // #chat is only Mina: once she is off (or there is no backend) leave for the page it came from.
    else if (page === "Chat" && (mock || companionMode === "off")) go(chatFrom.page);
  }, [page, go, mock, companionMode, chatFrom.page]);
  // Course textbooks only after the workspace handoff; the Library tab itself stays the full Library.
  useEffect(() => {
    if (page !== "Sources" || booksFor) setLibraryCourse(undefined);
    if (page !== "Sources") {
      setBooksFor(null);
      setRestoreLibrary(null);
    }
  }, [page, booksFor]);
  // An Apply whose outcome is unknown stays flagged after a fallback until the learner dismisses it.
  const [carried, setCarried] = useState("");
  const [accountLevel, setAccountLevel] = useState<User["account_level"]>("university");
  const [profileLanguage, setProfileLanguage] = useState<User["language"]>(null);
  const k12 = accountLevel === "k12";
  const appLanguage = uiLanguage({ account_level: accountLevel, language: profileLanguage });
  function selectDetail(id: string | null, course?: OwnedCourse, roadmapId?: string) {
    const url = new URL(location.href);
    if (id) {
      url.searchParams.set("course_detail", id);
      url.searchParams.set("course", id);
      selectedId.current = id;
      setSelectedCourse(course ?? { id, title: workspaceSamples.find(c => c.id === id)?.title ?? "Selected course", level: "" });
      setShowCourses(false);
    }
    else url.searchParams.delete("course_detail");
    for (const key of [...url.searchParams.keys()]) if (key.startsWith("kg_")) url.searchParams.delete(key);
    if (roadmapId) url.searchParams.set("kg_roadmap", roadmapId);
    url.hash = "roadmap";
    history.pushState(null, "", url);
    setDetailId(id);
    go("Roadmap");
  }
  useEffect(() => {
    const restore = () => setDetailId(new URLSearchParams(location.search).get("course_detail"));
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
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
    url.searchParams.delete("course_detail");
    setDetailId(null);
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
      const id = query.get("course_detail") ?? query.get("course");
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
    setProfileFailed(false);
    void new ApiClient(token).request<User>("/api/v1/me")
      .then(({ companion_mode, account_level, language }) => {
        if (active) setAccountLevel(account_level);
        if (active) setProfileLanguage(language ?? null);
        if (active) setCompanionMode(companion_mode ?? "buddy");
      })
      .catch(() => {
        if (!active) return;
        setCompanionMode(null);
        setProfileFailed(true);
      });
    return () => { active = false; };
  }, [mock, token, profileAttempt]);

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
    setDetailId(null);
    setMina(null);
    setLibraryCourse(undefined);
    setBooksFor(null);
    setCarried("");
    selectedId.current = null;
    setUploadVisible(false);
    setSelectedCourse(null);
    setShowCourses(true);
    setJourneyVersion((v) => v + 1);
    setSettings(false);
    setCompanionMode(null);
    setProfileFailed(false);
    setAccountLevel("university");
    setProfileLanguage(null);
    setToken(null);
  }, [sample, switchSample]);
  // Only the learner's own Sign out revokes the bearer; a failed load or a 401 just leaves.
  const logOut = () => {
    if (token) void new ApiClient(token).request("/api/v1/auth/logout", "POST").catch(() => {});
    signOut();
  };
  // Panels on the shared client (Today, course progress) report an ended session here.
  useEffect(() => {
    window.addEventListener(SESSION_ENDED, signOut);
    return () => window.removeEventListener(SESSION_ENDED, signOut);
  }, [signOut]);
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
      // The nav's Library tab is the full Library, even when the course textbooks are open.
      go={(next) => { setBooksFor(null); go(next); }}
      title={title}
      subtitle={subtitle}
      trail={[
        // The full Library filters by its own course, so it shows no workspace course here.
        ...(selectedCourse && page !== "Library" && !(page === "Sources" && !booksFor)
          ? [selectedCourse.title]
          : []),
        page === "Companion" || page === "Chat" ? "Mina" : pageLabels[page],
      ]}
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
                onProfileChange={profile => { updateMode(profile); refreshMina(n => n + 1); }}
              />
            )}
            <AppearancePicker />
            {!mock && !sample && (
              <>
                <hr />
                <button
                  className="button"
                  type="button"
                  onClick={logOut}
                >
                  Sign out
                </button>
              </>
            )}
          </Modal>
        )
      }
    >
      {!mock && token && companionMode && companionMode !== "off" && (
        <MinaPanel key={token} context={minaMinimized ? null : mina} hidden={settings}
          courseId={minaCourse} k12={k12} language={appLanguage}
          onSuggest={prompt => openMina({ ...mina, prompt })}
          label={pageLabels[page]} onClose={() => setMinaMinimized(true)}
          docked={page === "Chat"}
          onExpand={() => {
            keepMinaContext.current = true;
            setChatFrom({ page, course: minaCourse, booksFor, libraryCourse: libraryCourse ?? "" });
            go("Chat");
          }}
          onCollapse={() => {
            keepMinaContext.current = true;
            setMinaMinimized(false);
            setMina(current => current ?? {});
            if (chatFrom.page === "Sources") {
              setBooksFor(chatFrom.booksFor ?? null);
              setRestoreLibrary(chatFrom.libraryCourse ?? null);
            }
            go(chatFrom.page);
          }}
          onOpen={() => {
            setMinaMinimized(false);
            setMina(mina?.nodeId && mina.courseId === minaCourse ? mina :
              page === "Roadmap" && detailId ? { courseId: detailId, topic: selectedCourse?.title } : {});
          }}>
          <MinaChat courseId={minaCourse}
            activeNodeTitle={mina?.nodeId && mina.courseId === minaCourse ? mina.topic : undefined}
            refreshKey={minaRevision} token={token} initialMessage={mina?.prompt} initialMessageId={mina?.requestId}
            onUnauthorized={signOut} onProfileChange={updateMode}
            onNavigate={go} />
        </MinaPanel>
      )}
      {page === "Chat" && !mock && profileFailed && (
        <section className="card core-panel" role="alert">
          <p>Mina could not load your profile, so the chat is not open yet.</p>
          <div className="core-actions">
            <button type="button" onClick={() => retryProfile(n => n + 1)}>Try again</button>
            <button type="button" onClick={() => go(chatFrom.page)}>Back</button>
          </div>
        </section>
      )}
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
      {!mock && page !== "Schedule" && page !== "Workspace" && page !== "Companion" && page !== "Chat" && <WeeklyReminder open={()=>go("Schedule")} />}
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
      {page === "Roadmap" && !detailId && (mock || sample) && <section className="card core-panel"><h2>Sample course workspaces</h2>
        {workspaceSamples.map(c => <button key={c.id} onClick={() => selectDetail(c.id)}>{c.title}</button>)}</section>}
      {page === "Roadmap" && !detailId && selectedCourse && !mock && !sample &&
        <button onClick={() => selectDetail(selectedCourse.id, selectedCourse, new URLSearchParams(location.search).get("kg_roadmap") ?? undefined)}>Open weekly course workspace</button>}
      {page === "Roadmap" && detailId && <CourseWorkspaceView courseId={detailId} preview={mock || sample}
        k12={(mock || sample) ? detailId === "crs_toan11_k12" : k12}
        onMissing={mock || sample ? undefined : (roadmapId, notice) => {
          if (notice) setCarried(notice);
          openCourse(
            selectedCourse?.id === detailId ? selectedCourse : { id: detailId, title: "Selected course", level: "" },
            roadmapId, !roadmapId,
          );
        }}
        // Back keeps the saved graph that opened this workspace, so the overview can still show it.
        back={() => selectDetail(null, undefined, new URLSearchParams(location.search).get("kg_roadmap") ?? undefined)} library={() => { setBooksFor(detailId); go("Sources"); }}
        mina={token && companionMode && companionMode !== "off" ? (prompt, nodeId, topic) => openMina({ courseId: detailId, nodeId, topic: topic ?? selectedCourse?.title, prompt }) : undefined} />}
      {carried && <p role="status">{carried} <button onClick={() => setCarried("")}>Dismiss</button></p>}
      {!(page === "Roadmap" && detailId) && (mock ||
        page === "Roadmap" ||
        selectedCourse ||
        new URLSearchParams(location.search).has("kg_roadmap")) && (
        <CoreJourney
          k12={k12}
          key={journeyVersion}
          page={page}
          go={go}
          mock={mock}
          courseId={selectedCourse?.id}
          courseTitle={selectedCourse?.title}
          onOpenCourse={(course, roadmapId, resume) => {
            if (roadmapId && !mock && !sample) {
              selectDetail(course.id, course, roadmapId);
            } else openCourse(course, roadmapId, resume);
          }}
          resumeSyllabus={resumeSyllabus}
          onRoadmapCourse={setJourneyCourse}
        />
      )}
      {page === "Home" && <TodayPage go={go} livePlan={!mock} k12={k12} />}
      {page === "Sources" && !booksFor && <ResourceLibrary key={token ?? "preview"} initialCourse={restoreLibrary ?? selectedCourse?.id} onCourseChange={setLibraryCourse}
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
            openMina={companionMode && companionMode !== "off" ? () => openMina({ topic: "Schedule", prompt: "Nhờ Mina sắp xếp lại lịch học hôm nay." }) : undefined} />}
        </>
      )}
      {page === "Sources" && booksFor && <WorkspaceBooks key={booksFor} id={booksFor} preview={mock || sample} back={() => go("Roadmap")} />}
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
