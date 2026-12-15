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

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </React.StrictMode>,
);
