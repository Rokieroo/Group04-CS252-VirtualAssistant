import React from "react";
import { createRoot } from "react-dom/client";
import { backendEnabled } from "../api/backend";
import { installPreview } from "./data/preview";
import NightApp from "./NightApp";
import { applySavedTheme } from "./theme/theme";
import "./theme/fonts";
import "./theme/tokens.css";
import "./theme/night.css";

// Before the first render, so a saved theme mode or accent never flashes the default.
applySavedTheme();

// Without a backend the Night UI runs on recorded sample data (see data/preview.ts); its routes
// must be in place before the first request.
void (backendEnabled ? Promise.resolve() : installPreview()).then(() =>
  createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <NightApp />
    </React.StrictMode>,
  ),
);
