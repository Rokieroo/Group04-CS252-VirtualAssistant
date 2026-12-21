import { useCallback, useEffect, useState } from "react";
import type { AchievementNotice } from "../../api/companion";

export const UNLOCK_NOTICE_MS = 6000;

/** The latest achievement unlock: it leaves by itself, but waits while hovered or focused. */
export function useUnlockNotices() {
  const [items, setItems] = useState<AchievementNotice[]>([]);
  const [held, setHeld] = useState(false);

  const show = useCallback((next: AchievementNotice[]) => {
    if (next.length) setItems(next);
  }, []);
  const clear = useCallback(() => {
    setItems([]);
    setHeld(false);
  }, []);

  useEffect(() => {
    if (!items.length || held) return;
    const timer = setTimeout(clear, UNLOCK_NOTICE_MS);
    return () => clearTimeout(timer);
  }, [items, held, clear]);

  const hold = {
    onMouseEnter: () => setHeld(true),
    onMouseLeave: () => setHeld(false),
    onFocus: () => setHeld(true),
    onBlur: () => setHeld(false),
  };
  return { items, show, clear, hold };
}
