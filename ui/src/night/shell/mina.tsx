import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

/**
 * Mina runs in the background at the app shell, never inside a tab (#341). Any screen opens her
 * with useMina().open({ courseId, nodeId, topic, prompt }); the panel keeps its conversation
 * across tabs.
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
}
const Ctx = createContext<MinaApi>({ isOpen: false, context: {}, open: () => {}, close: () => {} });
export const useMina = () => useContext(Ctx);

export function MinaProvider({ children }: { children: ReactNode }) {
  const [isOpen, setOpen] = useState(false);
  const [context, setContext] = useState<MinaContext>({});
  const [n, setN] = useState(0);
  const open = useCallback(
    (ctx: MinaContext = {}) => {
      setContext(ctx.prompt ? { ...ctx, requestId: n + 1 } : ctx);
      if (ctx.prompt) setN(n + 1);
      setOpen(true);
    },
    [n],
  );
  const close = useCallback(() => setOpen(false), []);
  const api = useMemo(() => ({ isOpen, context, open, close }), [isOpen, context, open, close]);
  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}
