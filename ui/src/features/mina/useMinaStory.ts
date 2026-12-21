import { useCallback, useEffect, useRef, useState } from "react";
import type { Language } from "../../api";
import { call, errorMessage } from "../../api/backend";
import type {
  AchievementNotice,
  StoryBeat,
  StoryChoiceOption,
  StoryChoiceResult,
  StoryState,
} from "../../api/companion";

export type StoryReaction = {
  text: string;
  mood: string;
  sceneId: string;
  chapterTitle: string;
  setting: string;
};

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export function useMinaStory({
  k12 = false,
  language,
  initialSceneId = null,
  sceneRequestSeq = 0,
  onUnlocked,
}: {
  k12?: boolean;
  language?: Language;
  initialSceneId?: string | null;
  sceneRequestSeq?: number;
  onUnlocked?: (items: AchievementNotice[]) => void;
}) {
  const [story, setStory] = useState<StoryState | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [confirmRestart, setConfirmRestart] = useState(false);
  const [error, setError] = useState("");
  const [reaction, setReaction] = useState<StoryReaction | null>(null);
  const [recapChapterId, setRecapChapterId] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const busyRef = useRef(false);
  const requestSeqRef = useRef(0);
  const loadAbortRef = useRef<AbortController | null>(null);
  const actionAbortRef = useRef<AbortController | null>(null);
  const onUnlockedRef = useRef(onUnlocked);
  onUnlockedRef.current = onUnlocked;
  const prevStoryRef = useRef<StoryState | null>(null);
  const prevLanguageRef = useRef<Language | undefined>(language);
  const prevSceneKeyRef = useRef<string>("");

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      loadAbortRef.current?.abort();
      actionAbortRef.current?.abort();
    };
  }, []);

  const preferredVi = language ? language === "vi" : k12;
  const vi = language ? language === "vi" : story ? story.language === "vi" : k12;
  const viRef = useRef(vi);
  viRef.current = vi;

  const load = useCallback(async () => {
    loadAbortRef.current?.abort();
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const seq = ++requestSeqRef.current;

    setLoading(true);
    setError("");
    try {
      const next = await call<StoryState>("/ai/companion/story", {
        signal: controller.signal,
      });
      if (controller.signal.aborted || !mountedRef.current || seq !== requestSeqRef.current) {
        return;
      }
      const prev = prevStoryRef.current;
      if (prev && (prev.route !== next.route || prev.language !== next.language)) {
        setReaction(null);
      }
      prevStoryRef.current = next;
      setStory(next);
    } catch (caught) {
      if (isAbortError(caught) || controller.signal.aborted || !mountedRef.current || seq !== requestSeqRef.current) {
        return;
      }
      setError(
        errorMessage(
          caught,
          preferredVi ? "Chưa tải được câu chuyện của Mina." : "Couldn’t load Mina’s story.",
        ),
      );
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [preferredVi]);

  useEffect(() => {
    void load();
  }, [load, language]);

  useEffect(() => {
    if (prevLanguageRef.current !== language) {
      prevLanguageRef.current = language;
      setReaction(null);
    }
  }, [language]);

  // Sync recap cleanly from already-loaded chapters without issuing a redundant GET.
  useEffect(() => {
    if (!story) return;
    const sceneKey = initialSceneId ? `${initialSceneId}:${sceneRequestSeq}` : "";
    if (sceneKey === prevSceneKeyRef.current) return;
    prevSceneKeyRef.current = sceneKey;
    if (!initialSceneId) {
      setRecapChapterId(null);
      return;
    }
    const matched = story.chapters.find(
      (c) => c.scene_id === initialSceneId && c.status === "finished" && c.completed_beats.length > 0,
    );
    setRecapChapterId(matched ? matched.id : null);
  }, [initialSceneId, sceneRequestSeq, story]);

  const busy = submitting || restarting;

  const pickChoice = useCallback(
    async (beat: StoryBeat, option: StoryChoiceOption, onAfterChoice?: () => void) => {
      if (!story || busyRef.current || busy) return;
      const chapter = story.chapters.find((c) => c.id === beat.chapter_id);
      actionAbortRef.current?.abort();
      const controller = new AbortController();
      actionAbortRef.current = controller;
      const seq = ++requestSeqRef.current;

      busyRef.current = true;
      setSubmitting(true);
      setError("");
      try {
        const result = await call<StoryChoiceResult>("/ai/companion/story/choices", {
          method: "POST",
          body: JSON.stringify({ beat_id: beat.id, choice_id: option.id }),
          signal: controller.signal,
        });
        if (controller.signal.aborted || !mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        onAfterChoice?.();
        prevStoryRef.current = result.story;
        setStory(result.story);
        setReaction({
          text: result.reaction,
          mood: result.mood,
          sceneId: chapter?.scene_id ?? "desk",
          chapterTitle: chapter?.title ?? "",
          setting: chapter?.setting ?? "",
        });
        if (result.newly_unlocked?.length) {
          onUnlockedRef.current?.(result.newly_unlocked);
        }
      } catch (caught) {
        if (isAbortError(caught) || controller.signal.aborted || !mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        setError(
          errorMessage(
            caught,
            viRef.current ? "Không thể lưu lựa chọn lúc này." : "Couldn’t save that choice right now.",
          ),
        );
      } finally {
        if (actionAbortRef.current === controller) {
          actionAbortRef.current = null;
        }
        if (mountedRef.current && seq === requestSeqRef.current) {
          busyRef.current = false;
          setSubmitting(false);
        } else if (!actionAbortRef.current) {
          busyRef.current = false;
        }
      }
    },
    [story, busy],
  );

  const handleRestart = useCallback(async () => {
    if (busyRef.current || busy) return;
    actionAbortRef.current?.abort();
    const controller = new AbortController();
    actionAbortRef.current = controller;
    const seq = ++requestSeqRef.current;

    busyRef.current = true;
    setRestarting(true);
    setError("");
    try {
      const fresh = await call<StoryState>("/ai/companion/story/restart", {
        method: "POST",
        signal: controller.signal,
      });
      if (controller.signal.aborted || !mountedRef.current || seq !== requestSeqRef.current) {
        return;
      }
      prevStoryRef.current = fresh;
      setStory(fresh);
      setReaction(null);
      setRecapChapterId(null);
      setConfirmRestart(false);
    } catch (caught) {
      if (isAbortError(caught) || controller.signal.aborted || !mountedRef.current || seq !== requestSeqRef.current) {
        return;
      }
      setError(
        errorMessage(
          caught,
          viRef.current ? "Chưa thể khởi động lại câu chuyện." : "Couldn’t restart the story right now.",
        ),
      );
    } finally {
      if (actionAbortRef.current === controller) {
        actionAbortRef.current = null;
      }
      if (mountedRef.current && seq === requestSeqRef.current) {
        busyRef.current = false;
        setRestarting(false);
      } else if (!actionAbortRef.current) {
        busyRef.current = false;
      }
    }
  }, [busy]);

  return {
    story,
    loading,
    submitting,
    restarting,
    busy,
    confirmRestart,
    setConfirmRestart,
    error,
    reaction,
    setReaction,
    recapChapterId,
    setRecapChapterId,
    vi,
    load,
    pickChoice,
    handleRestart,
  };
}
