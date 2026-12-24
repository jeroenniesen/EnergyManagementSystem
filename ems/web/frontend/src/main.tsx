import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import { I18nProvider } from "./i18n";
import "./styles.css";
import "./resident.css";
import "./energyHome.css";
import "./workspace.css";
import { applyTheme, readStoredTheme } from "./theme";

// Apply the cached theme synchronously, before React paints, to avoid a wrong-theme flash.
applyTheme(readStoredTheme());

// After an upgrade, a page that was already open asks for screen files that no longer exist. Load the
// new version once; a second failure within a minute is a real outage and shows in ScreenBoundary.
window.addEventListener("vite:preloadError", (event) => {
  const key = "ems.reloadedForNewVersion";
  try {
    if (Date.now() - Number(sessionStorage.getItem(key) ?? 0) < 60_000) return;
    sessionStorage.setItem(key, String(Date.now()));
  } catch {
    return; // no storage, no way to prevent a reload loop
  }
  event.preventDefault();
  location.reload();
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </React.StrictMode>,
);
