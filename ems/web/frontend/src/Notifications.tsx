import { useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized, tr } from "./i18n";
import { Icon } from "./icons";
import { pollVisible } from "./pollVisible";

const T = localized({
  nl: { title: "Meldingen", unread: (n: number) => `Meldingen — ${n} ongelezen`, markAll: "Alles gelezen", empty: "Nog geen meldingen." },
  en: { title: "Notifications", unread: (n: number) => `Notifications — ${n} unread`, markAll: "Mark all read", empty: "No notifications yet." },
});

// B-20: the header bell — an in-app surface for the notification outbox (GET /api/notifications).
// Best-effort, like the other dashboard polls: a failed fetch just leaves the last-known state.
export type NotificationItem = {
  id: number;
  ts: string;
  key: string;
  title: string;
  body: string;
  confidence: string | null;
  read: boolean;
  delivered: string[];
  dedupe_key: string | null;
  price_start?: string;
};
type NotificationsResp = { items: NotificationItem[]; unread: number };

const POLL_MS = 60000;
const FEED_LIMIT = 10;

function relativeTime(iso: string): string {
  const diffSec = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  const fmt = new Intl.RelativeTimeFormat(locale(), { numeric: "auto", style: "short" });
  if (!Number.isFinite(diffSec)) return "—";
  if (diffSec < 60) return fmt.format(0, "second");
  if (diffSec < 3600) return fmt.format(-Math.floor(diffSec / 60), "minute");
  if (diffSec < 86400) return fmt.format(-Math.floor(diffSec / 3600), "hour");
  return fmt.format(-Math.floor(diffSec / 86400), "day");
}

function destination(key: string) {
  switch (key) {
    case "weekly_digest": return {view:"day", label:tr("Bekijk mijn week","View my week")} as const;
    case "charge_goal_risk": return {view:"day", label:tr("Vergelijk laadopties","Compare charge options")} as const;
    case "charge_goal_reached": return {view:"day", label:tr("Bekijk mijn dag","View my day")} as const;
    case "ev_departure_risk":
    case "ev_plug_in":
    case "charge_blocked_by_cap": return {view:"car", label:tr("Bekijk laadplan auto","View car plan")} as const;
    case "ev_charging_expensive": return {view:"insights", label:tr("Bekijk inzichten","View insights")} as const;
    case "appliance_tip": return {view:"dashboard", label:tr("Bekijk het advies","View advice")} as const;
  }
}

export function PriceHour({stamp}: {stamp?:string}) {
  const start = Date.parse(stamp ?? "");
  const end = start + 3600000;
  const [now,tick] = useState(Date.now);
  useEffect(()=>{
    if (!Number.isFinite(end) || now >= end) return;
    const timer = window.setTimeout(()=>tick(Date.now()), Math.min(end-now,60000));
    return ()=>window.clearTimeout(timer);
  },[now,end]);
  const time=(ts:number)=>new Date(ts).toLocaleTimeString(locale(),{hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
  const date=(ts:number)=>new Date(ts).toLocaleDateString(locale(),{day:"numeric",month:"short",year:"numeric"});
  return <details>
    <summary className="notif-item-title">{tr("Negatieve stroomprijs","Negative price")}
      {Number.isFinite(start) && <span className="notif-item-body">{date(start)} · {time(start)} – {date(start)!==date(end)&&date(end)+" "}{time(end)}
        {now>=end && tr(" · Dit uur is voorbij"," · This hour has passed")}</span>}
    </summary>
    {Number.isFinite(start)?<>
      <small>{tr("Lokale tijd op dit toestel","Local time on this device")}</small>
      {Array.from({length:4},(_,i)=><div key={i}>{time(start+i*900000)} – {time(start+(i+1)*900000)}</div>)}
      {now<end&&<p>{tr("In dit uur ligt de stroomprijs inclusief kosten onder nul.","The price including fees is below zero during this hour.")}</p>}
    </>:<span>{tr("Oorspronkelijk tijdvak niet beschikbaar.","Original time unavailable.")}</span>}
  </details>;
}

export function NotificationBell({ canOperate = true, onSelect }: {
  canOperate?: boolean;
  onSelect?: (view: "day" | "car" | "insights" | "dashboard") => void;
} = {}) {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    function poll() {
      apiFetch(`/api/notifications?limit=${FEED_LIMIT}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((b: NotificationsResp | null) => {
          if (alive && b) {
            setItems(b.items);
            setUnread(b.unread);
          }
        })
        .catch(() => {
          /* best-effort — keep the last-known state */
        });
    }
    const stop = pollVisible(poll, POLL_MS);
    return () => {
      alive = false;
      stop();
    };
  }, []);

  // Esc closes; a click outside the bell+panel closes.
  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        wrapRef.current?.querySelector("button")?.focus();
      }
    }
    function onClick(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  async function markAllRead() {
    // Optimistic: the dot clears immediately; a failed POST just leaves it stale until next poll.
    setItems((prev) => prev.map((n) => ({ ...n, read: true })));
    setUnread(0);
    try {
      await apiFetch("/api/notifications/read", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ all: true }),
      });
    } catch {
      /* best-effort — the unread count resyncs on the next poll */
    }
  }

  return (
    <div className="notif-bell-wrap" ref={wrapRef}>
      <button
        type="button"
        className="notif-bell"
        data-testid="notif-bell"
        aria-label={unread > 0 ? T.unread(unread) : T.title}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <Icon name="bell" />
        {unread > 0 && <span className="notif-dot" data-testid="notif-unread-dot" />}
      </button>
      {open && (
        <div
          className="notif-panel"
          role="dialog"
          aria-label={T.title}
          data-testid="notif-panel"
        >
          <div className="notif-panel-head">
            <span className="metric-label">{T.title}</span>
            {canOperate && (
              <button
                type="button"
                className="btn-ghost notif-mark-all"
                data-testid="notif-mark-all-read"
                disabled={unread === 0}
                onClick={markAllRead}
              >
                {T.markAll}
              </button>
            )}
          </div>
          {items.length === 0 ? (
            <p className="notif-empty" data-testid="notif-empty">{T.empty}</p>
          ) : (
            <ul className="notif-list">
              {items.map((n) => {
                const target = destination(n.key);
                return (
                <li
                  key={n.id}
                  className={`notif-item${n.read ? "" : " notif-unread"}`}
                  data-testid={`notif-item-${n.id}`}
                >
                  {n.key==="negative_hour"?<PriceHour stamp={n.price_start}/>:<>
                    <span className="notif-item-title">{n.title}</span>
                    <span className="notif-item-body">{n.body}</span>
                  </>}
                  {n.key === "ev_tibber_link" && <a className="notif-preferences" href="#manage/settings/ev"
                    onClick={() => setOpen(false)}>{tr("Tibber-koppeling bekijken", "View Tibber connection")} ›</a>}
                  {target && <a className="notif-preferences" href={"#" + target.view}
                    onClick={() => { setOpen(false); onSelect?.(target.view); }}>{target.label} ›</a>}
                  <time className="notif-item-time" dateTime={n.ts}>{relativeTime(n.ts)}</time>
                </li>
                );
              })}
            </ul>
          )}
          <a className="notif-preferences" href="#manage/settings/notify" onClick={() => setOpen(false)}>
            {tr("Meldingsvoorkeuren", "Notification preferences")}
          </a>
        </div>
      )}
    </div>
  );
}
