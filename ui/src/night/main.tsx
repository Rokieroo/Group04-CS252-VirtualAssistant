import React from "react";
import { createRoot } from "react-dom/client";
import { backendEnabled } from "../api/backend";
import { installPreview } from "./data/preview";
import NightApp from "./NightApp";
import { applySavedAccent } from "./screens/account/accent";
import "./theme/fonts";
import "./theme/night.css";

// Without a backend the Night UI runs on recorded sample data (see data/preview.ts).
if (!backendEnabled) installPreview();
// Before the first render, so a saved accent never flashes the default violet.
applySavedAccent();

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <NightApp />
  </React.StrictMode>,
);
