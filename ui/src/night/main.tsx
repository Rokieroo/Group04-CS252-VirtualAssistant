import React from "react";
import { createRoot } from "react-dom/client";
import { backendEnabled } from "../api/backend";
import NightApp from "./NightApp";
import { applySavedTheme } from "./theme/theme";
import "./theme/fonts";
import "./theme/tokens.css";
import "./theme/night.css";

async function boot() {
  // Without a backend the Night UI dynamically loads recorded sample data (never bundled into api builds).
  if (!backendEnabled) {
    const { installPreview, loadPreviewRoutes } = await import("./data/preview");
    installPreview();
    await loadPreviewRoutes();
  }
  // Before the first render, so a saved theme mode or accent never flashes the default.
  applySavedTheme();

  createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <NightApp />
    </React.StrictMode>,
  );
}

void boot();
