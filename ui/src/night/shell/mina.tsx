import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";

/**
 * Mina runs in the background at the app shell, never inside a tab (#341). Any screen opens her
 * with useMina().open({ courseId, nodeId, topic, prompt }); the panel keeps its conversation
 * across tabs. Full screen is the #chat route: its page hands Mina a `dock` element and the same
 * panel renders there, beside the rail, until the learner leaves.
 */
export interface MinaContext {
  courseId?: string;
  nodeId?: string;
  topic?: string;
  /** A message to send right away (e.g. "Nhờ Mina sắp xếp lại lịch học hôm nay."). */
  prompt?: string;
  /** Increments for every prompt so the same text can be sent twice. */
  requestId?: number;
}
interface MinaApi {
  isOpen: boolean;
  context: MinaContext;
  open: (ctx?: MinaContext) => void;
  close: () => void;
  /** Where #chat renders Mina; null everywhere else. */
  dock: HTMLElement | null;
  setDock: (el: HTMLElement | null) => void;
  /** The #hash full screen was opened from, so leaving it goes back there. */
  chatFrom: string;
  setChatFrom: (hash: string) => void;
  /** Leave #chat for the page it was opened from, read at call time so it is never stale. */
  leaveChat: () => void;
}
const Ctx = createContext<MinaApi>({
  isOpen: false, context: {}, open: () => {}, close: () => {},
  dock: null, setDock: () => {}, chatFrom: "#courses", setChatFrom: () => {}, leaveChat: () => {},
});
export const useMina = () => useContext(Ctx);

export function MinaProvider({ children }: { children: ReactNode }) {
  const [isOpen, setOpen] = useState(false);
  const [context, setContext] = useState<MinaContext>({});
  const requestIdRef = useRef(0);
  const [dock, setDock] = useState<HTMLElement | null>(null);
  const [chatFrom, setChatFromState] = useState("#courses");
  // The latest origin, updated in the same call as the state, so a leave in the same render
  // (or before the next one) still goes back to the right page.
  const chatFromRef = useRef("#courses");
  const setChatFrom = useCallback((hash: string) => {
    chatFromRef.current = hash;
    setChatFromState(hash);
  }, []);
  const leaveChat = useCallback(() => {
    history.replaceState(null, "", chatFromRef.current);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, []);
  const open = useCallback((ctx: MinaContext = {}) => {
    if (ctx.prompt) {
      const requestId = ++requestIdRef.current;
      setContext({ ...ctx, requestId });
    } else {
      setContext(ctx);
    }
    setOpen(true);
  }, []);
  const close = useCallback(() => setOpen(false), []);
  const api = useMemo(
    () => ({ isOpen, context, open, close, dock, setDock, chatFrom, setChatFrom, leaveChat }),
    [isOpen, context, open, close, dock, chatFrom, setChatFrom, leaveChat],
  );
  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}
