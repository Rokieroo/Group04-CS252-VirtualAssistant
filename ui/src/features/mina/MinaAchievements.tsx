import { useCallback, useEffect, useState } from "react";
import type { Language } from "../../api";
import { call, errorMessage } from "../../api/backend";
import type { AchievementNotice } from "./MinaStory";
import "./achievements.css";

export type AchievementItem = {
  id: string;
  category: "chat" | "study" | "story";
  title: string;
  description: string;
  current: number;
  target: number;
  unlocked: boolean;
  unlocked_at: string | null;
};

export type AchievementsPayload = {
  language: "en" | "vi";
  items: AchievementItem[];
  newly_unlocked: string[];
  unlocked_count: number;
  total_count: number;
};

function categoryGlyph(category: AchievementItem["category"], unlocked: boolean): string {
  if (!unlocked) return "○";
  if (category === "chat") return "✦";
  if (category === "study") return "★";
  return "♥";
}

export function MinaAchievements({
  k12 = false,
  language,
  onUnlocked,
}: {
  k12?: boolean;
  language?: Language;
  onUnlocked?: (items: AchievementNotice[]) => void;
}) {
  const [data, setData] = useState<AchievementsPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const preferredVi = language ? language === "vi" : k12;

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const next = await call<AchievementsPayload>("/ai/companion/achievements");
      setData(next);
      if (next.newly_unlocked.length > 0 && onUnlocked) {
        const ids = new Set(next.newly_unlocked);
        const notices = next.items
          .filter((item) => ids.has(item.id))
          .map((item) => ({
            id: item.id,
            title: item.title,
            description: item.description,
          }));
        if (notices.length > 0) onUnlocked(notices);
      }
    } catch (caught) {
      setError(
        errorMessage(
          caught,
          preferredVi ? "Chưa tải được thành tựu của bạn." : "Couldn’t load your achievements.",
        ),
      );
    } finally {
      setLoading(false);
    }
  }, [preferredVi, onUnlocked]);

  useEffect(() => {
    void load();
  }, [load, language]);

  const vi = language ? language === "vi" : data ? data.language === "vi" : k12;

  if (loading && !data) {
    return (
      <section
        className="mina-achievements"
        aria-label={vi ? "Thành tựu cùng Mina" : "Mina Achievements"}
      >
        <p role="status" className="mina-achievements-status">
          {vi ? "Đang kiểm tra thành tựu…" : "Checking achievements…"}
        </p>
      </section>
    );
  }

  if (!data) {
    return (
      <section
        className="mina-achievements"
        aria-label={vi ? "Thành tựu cùng Mina" : "Mina Achievements"}
      >
        <p role="alert" className="mina-achievements-error">
          {error || (vi ? "Không thể tải thành tựu." : "Achievements unavailable.")}
        </p>
        <button
          type="button"
          className="mina-story-secondary-btn"
          onClick={() => void load()}
        >
          {vi ? "Thử lại" : "Retry"}
        </button>
      </section>
    );
  }

  const newlySet = new Set(data.newly_unlocked);

  return (
    <section
      className="mina-achievements"
      aria-label={vi ? "Thành tựu cùng Mina" : "Mina Achievements"}
    >
      <div className="mina-achievements-header">
        <h3 className="mina-achievements-title">
          {vi ? "Thành tựu" : "Achievements"}
        </h3>
        <span className="mina-achievements-count">
          {vi
            ? `${data.unlocked_count}/${data.total_count} đã mở`
            : `${data.unlocked_count}/${data.total_count} unlocked`}
        </span>
      </div>

      <ul className="mina-achievements-grid">
        {data.items.map((item) => {
          const pct = item.target > 0 ? Math.min(100, Math.round((item.current / item.target) * 100)) : 0;
          const isNew = newlySet.has(item.id);
          return (
            <li
              key={item.id}
              className="mina-badge-card"
              data-unlocked={String(item.unlocked)}
              data-new={String(isNew)}
            >
              <div className="mina-badge-top">
                <span className="mina-badge-icon" aria-hidden="true">
                  {categoryGlyph(item.category, item.unlocked)}
                </span>
                {isNew ? (
                  <span className="mina-badge-pill">{vi ? "Mới mở" : "New"}</span>
                ) : item.unlocked ? (
                  <span className="mina-badge-pill">{vi ? "Đã mở" : "Unlocked"}</span>
                ) : null}
              </div>
              <h4 className="mina-badge-name">{item.title}</h4>
              <p className="mina-badge-desc">{item.description}</p>
              <div className="mina-badge-progress-row">
                <span>
                  {item.current}/{item.target}
                </span>
                <span>{pct}%</span>
              </div>
              <div
                className="mina-badge-track"
                role="progressbar"
                aria-label={item.title}
                aria-valuenow={item.current}
                aria-valuemin={0}
                aria-valuemax={item.target}
              >
                <div className="mina-badge-fill" style={{ width: `${pct}%` }} />
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
