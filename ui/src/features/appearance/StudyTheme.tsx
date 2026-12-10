import { useLayoutEffect, useSyncExternalStore, type ReactNode } from "react";
import { Theme } from "@astryxdesign/core/theme";
import { neutralTheme } from "@astryxdesign/theme-neutral/built";
import { APPEARANCE_EVENT, currentAppearanceTheme, type Theme as Mode } from "./appearance";

const subscribe = (listener: () => void) => {
  window.addEventListener(APPEARANCE_EVENT, listener);
  return () => window.removeEventListener(APPEARANCE_EVENT, listener);
};

/** The Astryx mode each theme's controls render in; Night, Windy and Flame are Pathly's own. */
const ASTRYX_MODE: Record<Mode, "system" | "light" | "dark"> = {
  night: "dark",
  system: "system",
  light: "light",
  dark: "dark",
  windy: "light",
  flame: "light",
};

/** One provider for controls, native dialogs and saved Night/Light/Dark/Windy/Flame/device mode. */
export function StudyTheme({ children }: { children: ReactNode }) {
  const mode = useSyncExternalStore(subscribe, currentAppearanceTheme);
  const astryxMode = ASTRYX_MODE[mode];
  // Astryx writes its own mode to data-theme; put a custom theme back so its CSS applies.
  useLayoutEffect(() => {
    if (astryxMode !== mode) document.documentElement.dataset.theme = mode;
  }, [mode, astryxMode]);
  return (
    <Theme theme={neutralTheme} mode={astryxMode}>
      {children}
    </Theme>
  );
}
