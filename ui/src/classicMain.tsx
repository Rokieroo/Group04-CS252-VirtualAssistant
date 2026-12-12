import "./layers.css";
import "@astryxdesign/core/reset.css";
import "@astryxdesign/core/astryx.css";
import "@astryxdesign/theme-neutral/theme.css";
import "./features/appearance/study-ui.css";
import { StudyTheme } from "./features/appearance/StudyTheme";
import React from "react";
import { createRoot } from "react-dom/client";
import "./features/appearance/fonts.css";
import App from "./App";
import {
  applyAppearance,
  localAppearanceStore,
} from "./features/appearance/appearance";
import "./styles.css";
import "./features/appearance/appearance.css";
import "./features/appearance/night.css";
// Before the first render, so a saved accent/theme never flashes the default.
applyAppearance(localAppearanceStore.load());
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <StudyTheme>
      <App />
    </StudyTheme>
  </React.StrictMode>,
);
