import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { tr as t } from "./i18n";
import { pollVisible } from "./pollVisible";
import { siteClock, siteInstant } from "./softwareTime";
import mini from "./ems-mini.svg";
import "./Software.css";

type Status = {
  managed: boolean;
  version: string;
  zone: string;
  fresh: boolean;
  watching: boolean;
  can_manage: boolean;
  nightly: boolean;
  tibber: boolean;
  pending: boolean;
  alerts: boolean;
  backup_ok: boolean | null;
  last_backup: string | null;
  health?: string;
  sample?: number;
  gap?: [number, number];
  observed?: number;
  checked?: number;
  planned?: number;
  backup?: number;
  available?: string;
  notes?: string;
  enabled?: boolean;
  trusted?: boolean;
  phase?: string;
  result?: string;
  sequence?: string;
  revision?: number;
  receipt?: { id: string; accepted: boolean };
  events?: { at: number; code: string }[];
};
type Action = "check" | "schedule" | "reschedule" | "cancel" | "alerts";
const path = "/api/system/software";
const time = (stamp: number, zone: string) =>
  new Date(stamp * 1000).toLocaleString(undefined, {
    timeZone: zone,
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
const active = (s: Status) => !["idle", "scheduled", "staged"].includes(s.phase || "");
function eventName(code: string) {
  const events: Record<string, string> = {
    clock_skew: t("Controleer de klok van de Mini en Docker", "Check the Mini and Docker clocks"),
    healthy: t("EMS gereed", "EMS ready"),
    unexpected_exit: t("Onverwacht gestopt", "Unexpected stop"),
    starting: t("Opstarten", "Starting"),
    warming: t("Start controleren", "Checking startup"),
    engine_offline: t("Docker onbereikbaar", "Docker unavailable"),
    degraded: t("Gezondheidscontrole mislukt", "Health check failed"),
    start_limit: t("Herstarts gepauzeerd", "Restarts paused"),
    busy: t("Wacht op een veilig moment", "Waiting for a safe moment"),
    installed: t("Update geïnstalleerd", "Update installed"),
    rolled_back: t("Vorige versie weer actief", "Previous version running again"),
    cancelled: t("Planning geannuleerd", "Schedule cancelled"),
    window_expired: t("Tijdvenster verstreken. Kies opnieuw.", "Window expired. Choose again."),
    release_changed: t("Versie gewijzigd. Bekijk de update opnieuw.", "Version changed. Review again."),
    verification_failed: t("Updatecontrole mislukt", "Update check failed"),
    outdated_metadata: t("Verouderde versie-informatie", "Outdated version information"),
    recovery_required: t("Lokaal herstel nodig", "Local recovery required"),
    stopped_unverified: t("Start niet bevestigd", "Startup unconfirmed"),
    draining: t("Regeling veilig stoppen", "Stopping control safely"),
    trial: t("Proefstart", "Trial startup"),
    committed: t("Nieuwe versie controleren", "Checking new version"),
    rollback: t("Terugkeer voorbereiden", "Preparing rollback"),
    returning: t("Vorige versie controleren", "Checking previous version"),
    scheduled: t("Ingepland", "Scheduled"),
    staged: t("Voorbereid", "Prepared"),
    idle: t("Beschikbaar", "Ready"),
  };
  return events[code] || t("Controleer lokaal", "Check locally") + " · " + code;
}
function headline(s: Status) {
  if (!s.managed) return t("Lokaal geïnstalleerd", "Local installation");
  if (!s.fresh) return t("Wachten op de Mini", "Waiting for the Mini");
  if (s.health && s.health !== "healthy") return eventName(s.health);
  if (!s.trusted) return t("Updatebron instellen", "Set up an update source");
  if (active(s)) return eventName(s.phase!);
  if (s.planned) return t("Gepland voor ", "Scheduled for ") + time(s.planned, s.zone);
  if (s.available) return "EMS " + s.available;
  if (s.result) return eventName(s.result);
  return s.checked ? t("Je bent bij", "Up to date") : t("Nog niet gecontroleerd", "Not checked yet");
}
function guidance(s: Status) {
  if (!s.managed)
    return t(
      "Updates verlopen op deze Mac. Voor beheer in EMS is de lokale Supervisor nodig.",
      "Update on this Mac. In-app updates require the local Supervisor.",
    );
  if (!s.fresh)
    return t(
      "Controleer de lokale Supervisor en Docker Desktop.",
      "Check the local Supervisor and Docker Desktop.",
    );
  if (s.health && s.health !== "healthy")
    return t(
      "Softwarebeheer is tijdelijk gepauzeerd. Bekijk Herstel.",
      "Software management is paused. See Recovery.",
    );
  if (!s.trusted)
    return t(
      "Koppel op de Mini een vertrouwde, ondertekende updatebron.",
      "Connect a trusted, signed update source on the Mini.",
    );
  if (!s.can_manage)
    return t(
      "Alleen bekijken. Gebruik thuis een beheerderssessie.",
      "View only. Use a local administrator session at home.",
    );
  if (!s.enabled)
    return t(
      "Geef op de Mini eenmalig toestemming voor softwarebeheer.",
      "Enable software management once on the Mini.",
    );
  if (!s.watching && s.available)
    return t(
      "Accuregeling actief of niet bevestigd. Bijwerken wacht tot Alleen meekijken is bevestigd.",
      "Battery control active or unknown. Updates require confirmed Watch only mode.",
    );
  return s.planned
    ? s.zone + " · " + eventName(s.phase!)
    : s.available
      ? t("Bekijk de wijzigingen en kies een moment.", "Review the changes and choose a time.")
      : t("Alleen goedgekeurde versies worden geïnstalleerd.", "Only approved versions are installed.");
}
const offlineText = () =>
  t(
    "Controleer je netwerk. Na stroomuitval moet je mogelijk inloggen op de Mini en Docker Desktop starten. Controleer lokaal de status vóór je EMS opnieuw start.",
    "Check your network. After a power cut you may need to sign in on the Mini and start Docker Desktop. Check local status before restarting EMS.",
  );

export function Software() {
  const [s, setStatus] = useState<Status>();
  const [offline, setOffline] = useState(false);
  const [recovery, setRecovery] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<Status>();
  const [step, setStep] = useState<"review" | "now" | "plan" | "cancel">("review");
  const [input, setInput] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const waiting = useRef<{ id: string; until: number }>();
  const loading = useRef(false);
  const sending = useRef(false);
  async function refresh() {
    if (loading.current) return;
    loading.current = true;
    try {
      const r = await apiFetch(path, { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (!r.ok) {
        if ([401, 403, 404].includes(r.status)) {
          setStatus(undefined);
          setReview(undefined);
          setOffline(false);
          return;
        }
        throw Error();
      }
      const next: Status = await r.json();
      setStatus(next);
      setOffline(false);
      const ticket = waiting.current;
      if (ticket && (ticket.id === next.receipt?.id || Date.now() > ticket.until)) {
        setMessage(
          next.receipt?.id === ticket.id && next.receipt.accepted
            ? t("Verzoek bevestigd door de Mini.", "Request confirmed by the Mini.")
            : t("Niet bevestigd. Controleer de actuele status.", "Unconfirmed. Check current status."),
        );
        waiting.current = undefined;
        setBusy(false);
      }
    } catch {
      setOffline(true);
    } finally {
      loading.current = false;
    }
  }
  useEffect(() => pollVisible(refresh, () => (waiting.current ? 2000 : 9000)), []);
  useEffect(() => {
    if (review) dialog.current?.showModal();
    else dialog.current?.close();
  }, [review]);
  async function submit(action: Action, snap: Status, at = 0) {
    if (sending.current || busy || offline) return;
    sending.current = true;
    setBusy(true);
    setReview(undefined);
    setMessage("");
    try {
      const r = await apiFetch(path + "/approval", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: AbortSignal.timeout(10000),
        body: JSON.stringify({
          action,
          sequence: snap.sequence,
          revision: snap.revision,
          at,
          confirmed: action === "alerts" ? !snap.alerts : true,
        }),
      });
      if (!r.ok) {
        const problem = (await r.json()).detail;
        if (problem === "control_active") {
          setMessage(t("Controleer of Alleen meekijken actief is.", "Check that Watch only is active."));
          return;
        }
        if (problem === "invalid_time" || problem === "ambiguous_time") {
          setMessage(
            t(
              "Kies een nieuw tijdstip in de tijdzone van je huis.",
              "Choose another time in your home time zone.",
            ),
          );
          return;
        }
        throw Error();
      }
      const { ticket } = await r.json();
      if (ticket) {
        waiting.current = { id: ticket, until: Date.now() + 35000 };
        setMessage(t("Wachten op bevestiging van de Mini…", "Awaiting confirmation from the Mini…"));
      }
    } catch {
      setMessage(
        t(
          "Verzoek niet bevestigd. Controleer de status en probeer opnieuw.",
          "Request unconfirmed. Check status and try again.",
        ),
      );
    } finally {
      sending.current = false;
      await refresh();
      if (!waiting.current) setBusy(false);
    }
  }
  if (!s)
    return offline ? (
      <section className="sw-panel">
        <b>{t("Softwarestatus niet beschikbaar", "Software status unavailable")}</b>
        <p>{offlineText()}</p>
        <button onClick={refresh}>{t("Opnieuw proberen", "Retry")}</button>
      </section>
    ) : null;
  const locked = offline || busy || s.pending || !s.fresh || !s.can_manage;
  const editable = !locked && s.enabled && s.trusted && !active(s) && (!s.health || s.health === "healthy");
  function open(snapshot: Status, cancel = false) {
    setInput(siteClock(snapshot.planned || (snapshot.observed || 0) + 3600, snapshot.zone));
    setStep(cancel ? "cancel" : "review");
    setReview(snapshot);
  }
  const instant = review && siteInstant(input, review.zone);
  const now = Date.now() / 1000;
  const valid = instant && instant > now && instant <= now + 30 * 86400;
  const changed = review && (review.revision !== s.revision || review.sequence !== s.sequence);
  const last = s.observed ? time(s.observed, s.zone) + " · " + s.zone : "—";
  return (
    <section className="sw-panel">
      <div className="sw-tabs">
        {[t("Updates", "Updates"), t("Herstel", "Recovery")].map((x, i) => (
          <button key={x} aria-pressed={recovery === !!i} onClick={() => setRecovery(!!i)}>
            {x}
          </button>
        ))}
      </div>
      <div className="sw-grid">
        <div className="sw-hero">
          <img src={mini} alt="" />
          <strong>
            {recovery ? t("Systeemstatus", "System status") : t("Software-update", "Software update")}
          </strong>
          <h2>
            {offline
              ? t("Geen verbinding", "No connection")
              : recovery
                ? s.fresh
                  ? s.health && s.health !== "healthy"
                    ? eventName(s.health)
                    : t("Mini bereikbaar", "Mini reachable")
                  : t("Status onbekend", "Status unknown")
                : headline(s)}
          </h2>
          <p>
            {offline || (recovery && !s.fresh)
              ? offlineText()
              : recovery
                ? t("Laatst bevestigd · ", "Last confirmed · ") + last
                : guidance(s)}
          </p>
          {offline ? (
            <button onClick={refresh}>{t("Opnieuw proberen", "Retry")}</button>
          ) : !recovery && s.fresh && s.available ? (
            <>
              <button className="sw-main" onClick={() => open(s)}>
                {s.planned
                  ? t("Planning bekijken", "Review schedule")
                  : t("Update bekijken", "Review update")}
              </button>
              {s.planned && editable && (
                <button onClick={() => open(s, true)}>{t("Planning annuleren", "Cancel schedule")}</button>
              )}
            </>
          ) : (
            !recovery &&
            editable && (
              <button disabled={(s.observed || 0) - (s.checked || 0) < 60} onClick={() => submit("check", s)}>
                {t("Controleer op updates", "Check for updates")}
              </button>
            )
          )}
          <div role="status">
            {message || (s.pending ? t("Verzoek in behandeling", "Request pending") : "")}
          </div>
        </div>
        <div className="sw-details">
          <h3>
            {recovery ? t("Recente gebeurtenissen", "Recent events") : t("Op deze Mini", "On this Mini")}
          </h3>
          <p>
            EMS {s.version} · {last}
          </p>
          {recovery ? (
            <>
              <div>
                {t("Laatste meting", "Last reading")}
                <b>{s.sample ? time(s.sample, s.zone) : "—"}</b>
              </div>
              {s.gap && (
                <div>
                  {t("Tijd tussen metingen", "Interval between readings")}
                  <b>{Math.round((s.gap[1] - s.gap[0]) / 60)} min</b>
                  <small>
                    {time(s.gap[0], s.zone)} – {time(s.gap[1], s.zone)}
                  </small>
                </div>
              )}
              {s.events?.map((e, i) => (
                <div key={i}>
                  {eventName(e.code)}
                  <small>{time(e.at, s.zone)}</small>
                </div>
              ))}
              <details>
                <summary>{t("Hulp bij herstel", "Recovery help")}</summary>
                <p>{offlineText()}</p>
                <p>
                  {t(
                    "Bij herhaalde fouten stop je lokaal, bewaar je de actuele gegevens en onderzoek je de oorzaak. Start geen tweede installatie.",
                    "For repeated failures, stop locally, preserve current data and investigate the cause. Never start a second installation.",
                  )}
                </p>
              </details>
            </>
          ) : (
            <>
              {s.result && (
                <div>
                  {t("Laatste resultaat", "Last result")}
                  <b>{eventName(s.result)}</b>
                </div>
              )}
              <div>
                {t("Updatecontrole", "Last checked")}
                <b>{s.checked ? time(s.checked, s.zone) : "—"}</b>
              </div>
              <div>
                {t("Back-up", "Backup")}
                <b>
                  {s.backup_ok === false
                    ? t("Mislukt · controleer vrije ruimte", "Failed · check free space")
                    : s.backup_ok && s.last_backup
                      ? time(Date.parse(s.last_backup) / 1000, s.zone)
                      : "—"}
                </b>
              </div>
              {s.backup && (
                <div>
                  {t("Vorige gegevenskopie", "Previous data copy")}
                  <b>{time(s.backup, s.zone)}</b>
                </div>
              )}
              <div>
                {t("Auto", "Car")}
                <b>{s.tibber ? "Tibber" : t("Bekijk laadinstellingen", "See charging settings")}</b>
              </div>
              <div>
                {t("Elke nacht vol", "Full every night")}
                <b>{s.nightly ? t("Aan", "On") : t("Uit", "Off")}</b>
              </div>
              {s.fresh && s.can_manage && (
                <label>
                  <input
                    type="checkbox"
                    checked={s.alerts}
                    disabled={locked}
                    onChange={() => submit("alerts", s)}
                  />
                  {t("Meld updates en herstel", "Notify about updates and recovery")}
                </label>
              )}
            </>
          )}
        </div>
      </div>
      <dialog ref={dialog} aria-labelledby="sw-title" onCancel={() => setReview(undefined)}>
        {review && (
          <>
            <h2 id="sw-title">EMS {review.available}</h2>
            <p>{review.notes || t("Geen versienotities meegeleverd.", "No release notes provided.")}</p>
            <p>
              {t(
                "Tijdens de herstart zijn de app en metingen kort onderbroken. De laadinstellingen blijven behouden.",
                "The app and readings pause briefly during restart. Charging settings are preserved.",
              )}
            </p>
            {changed || !editable ? (
              <p>
                {changed
                  ? t(
                      "De versie of planning is gewijzigd. Open de update opnieuw.",
                      "Version or schedule changed. Open the update again.",
                    )
                  : offline
                    ? offlineText()
                    : guidance(s)}
              </p>
            ) : step === "cancel" ? (
              <button className="sw-main" onClick={() => submit("cancel", review)}>
                {t("Ja, planning annuleren", "Yes, cancel schedule")}
              </button>
            ) : !s.watching ? (
              <p>{guidance(s)}</p>
            ) : step === "plan" ? (
              <>
                <label>
                  {t("Kies binnen 30 dagen", "Choose within 30 days")} · {review.zone}
                  <input type="datetime-local" value={input} onChange={(e) => setInput(e.target.value)} />
                </label>
                {!valid && (
                  <p>
                    {t(
                      "Kies een geldig, eenduidig tijdstip in de toekomst.",
                      "Choose an unambiguous future time.",
                    )}
                  </p>
                )}
                <button
                  className="sw-main"
                  disabled={!valid}
                  onClick={() => submit(review.planned ? "reschedule" : "schedule", review, instant!)}
                >
                  {t("Planning bevestigen", "Confirm schedule")}
                </button>
              </>
            ) : step === "now" ? (
              <button
                className="sw-main"
                onClick={() => submit(review.planned ? "reschedule" : "schedule", review)}
              >
                {t("Ja, nu bijwerken", "Yes, update now")}
              </button>
            ) : (
              <>
                <button className="sw-main" onClick={() => setStep("plan")}>
                  {review.planned ? t("Tijd wijzigen", "Change time") : t("Inplannen", "Schedule")}
                </button>
                <button onClick={() => setStep("now")}>{t("Nu bijwerken", "Update now")}</button>
              </>
            )}
            <button onClick={() => setReview(undefined)}>{t("Sluiten", "Close")}</button>
          </>
        )}
      </dialog>
    </section>
  );
}
