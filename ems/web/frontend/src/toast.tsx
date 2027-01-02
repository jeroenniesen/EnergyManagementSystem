import { useEffect, useState } from "react";
import { tr } from "./i18n";
import "./toast.css";

type Toast = { text: string; bad?: boolean; undo?: () => void };
const EVENT = "ems-toast";

/** One short line at the bottom of the screen. A new one replaces the old one. */
export function toast(message: Toast) {
  window.dispatchEvent(new CustomEvent<Toast>(EVENT, { detail: message }));
}

export function ToastHost() {
  const [now, show] = useState<Toast>();
  useEffect(() => {
    const on = (e: Event) => show({ ...(e as CustomEvent<Toast>).detail });
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, []);
  useEffect(() => {
    if (!now) return;
    const timer = window.setTimeout(() => show(undefined), now.undo || now.bad ? 8000 : 3000);
    return () => window.clearTimeout(timer);
  }, [now]);
  return (
    <div className="toast-host">
      <div role="status">{now && !now.bad && <div className="toast"><span>{now.text}</span>
        {now.undo && <button type="button" onClick={() => { const undo = now.undo!; show(undefined); undo(); }}>
          {tr("Ongedaan maken", "Undo")}
        </button>}</div>}</div>
      <div role="alert">{now?.bad && <div className="toast"><span>{now.text}</span></div>}</div>
    </div>
  );
}
