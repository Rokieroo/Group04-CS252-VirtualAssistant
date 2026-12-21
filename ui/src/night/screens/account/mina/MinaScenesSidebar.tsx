import type { CompanionScene } from "../../../../api";
import { Mina as MinaSprite } from "../../../../components/Mina";
import type { Mood } from "../companion";

export function MinaScenesSidebar({
  docked,
  ready,
  isOff,
  activeView,
  typing,
  mood,
  scenes,
  nextScene,
  unlockedCount,
  totalScenes,
  nextUnlockNodesRemaining,
  t,
  onOpenScene,
}: {
  docked: boolean;
  ready: boolean;
  isOff: boolean;
  activeView: "chat" | "story" | "achievements";
  typing: boolean;
  mood: Mood;
  scenes: CompanionScene[];
  nextScene: CompanionScene | undefined;
  unlockedCount: number;
  totalScenes: number;
  nextUnlockNodesRemaining: number;
  t: (en: string, vi: string) => string;
  onOpenScene: (sceneId: string) => void;
}) {
  return (
    <aside className="acc-mina-side" aria-hidden={!docked || undefined}>
      {/* The story draws Mina in its own scene: never two of her on one screen. */}
      {activeView !== "story" && <MinaSprite typing={typing} mood={mood} />}
      {docked && ready && !isOff && scenes.length > 0 && (
        <div className="acc-scenes">
          <div className="row between" style={{ marginBottom: 8 }}>
            <span className="kicker">{t("Hangouts", "Điểm hẹn")}</span>
            <span className="faint mono" style={{ fontSize: 10.5 }}>
              {unlockedCount}/{totalScenes}
            </span>
          </div>
          <div className="scenes">
            {scenes.map((s) =>
              s.unlocked ? (
                <button
                  key={s.id}
                  type="button"
                  className="scene open acc-scene-btn"
                  title={s.description}
                  onClick={() => onOpenScene(s.id)}
                >
                  <b>{s.title}</b>
                  <span className="faint">{t("Unlocked", "Đã mở")}</span>
                </button>
              ) : (
                <div key={s.id} className={`scene ${s === nextScene ? "next" : "lock"}`} title={s.description}>
                  <b>{s.title}</b>
                  {s === nextScene ? (
                    <span className="muted">
                      {nextUnlockNodesRemaining} {t("stages to go", "chặng nữa")}
                    </span>
                  ) : (
                    <span>{s.description}</span>
                  )}
                </div>
              ),
            )}
          </div>
        </div>
      )}
    </aside>
  );
}
