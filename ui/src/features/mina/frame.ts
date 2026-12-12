import { createContext } from "react";

/**
 * Where Mina's chat renders. In the small floating panel the chat drops its own
 * header and moves its options into ``actions``, the panel's title bar.
 */
export const MinaFrame = createContext<{ compact: boolean; actions: HTMLElement | null }>({
  compact: false, actions: null,
});
