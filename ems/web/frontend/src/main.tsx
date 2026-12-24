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

// After an upgrade, a page that was already open asks for screen files that no longer exist: load the
// new version. Only when EMS answers, because reloading during an outage would replace the running app
// with the browser's error page; ScreenBoundary then shows the message. At most once a minute.
window.addEventListener("vite:preloadError", () => {
  const key = "ems.reloadedForNewVersion";
  void fetch("/health/live", { cache: "no-store" }).then((r) => {
    if (!r.ok || Date.now() - Number(sessionStorage.getItem(key) ?? 0) < 60_000) return;
    sessionStorage.setItem(key, String(Date.now()));
    location.reload();
  }).catch(() => { /* EMS unreachable, or no storage to prevent a reload loop */ });
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </React.StrictMode>,
);
