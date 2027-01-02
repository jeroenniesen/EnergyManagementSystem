import { useEffect, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";

type Role = "solar" | "ev";
export type Roles = {
  available: boolean;
  editable: boolean;
  leading?: boolean;
  broken?: boolean;
  pending?: boolean;
  solar?: string[];
  ev?: string[];
  options?: Record<Role, { key: string; name: string; issue?: string | null }[]>;
  chosen?: { leading: boolean; solar: string[]; ev: string[] } | null;
  evidence?: {
    since: string | null;
    hours: number;
    min_days: number;
    min_hours: number;
    last_difference: string | null;
    checks: { days: boolean; hours: boolean; outage: boolean; restart: boolean };
    passed: boolean;
  };
};

const date = (stamp: string) =>
  new Date(stamp).toLocaleString(locale(), { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });

/** What still has to happen before the new route may lead. */
export function remaining(e: NonNullable<Roles["evidence"]>): string[] {
  return [
    (!e.checks.days || !e.checks.hours) &&
      tr(`${e.min_days} dagen meelopen`, `run along for ${e.min_days} days`),
    !e.checks.outage && tr("een korte storing van een meter", "a short outage of a meter"),
    !e.checks.restart && tr("een herstart van EMS", "a restart of EMS"),
  ].filter((x): x is string => !!x);
}

export function RolesView({ data, save, busy = false, note = "" }: {
  data: Roles;
  save: (choice: { leading: boolean; solar: string[]; ev: string[]; confirm: boolean }) => void;
  busy?: boolean;
  note?: string;
}) {
  const stored = data.chosen ?? { leading: false, solar: ["meter"], ev: ["meter"] };
  // A meter this home does not have cannot be unticked, so it never enters the draft.
  const offered = (role: Role) => (data.options?.[role] ?? []).map((o) => o.key);
  const shown = { ...stored,
    solar: stored.solar.filter((x) => offered("solar").includes(x)),
    ev: stored.ev.filter((x) => offered("ev").includes(x)) };
  const [draft, edit] = useState(shown);
  const key = JSON.stringify(shown);
  useEffect(() => edit(JSON.parse(key)), [key]);
  // Nothing chosen where there is no meter means what it meant before: nobody has this role.
  const choice = (role: Role) =>
    draft[role].length || offered(role).includes("meter") ? draft[role] : ["meter"];
  const wanted = { ...draft, solar: choice("solar"), ev: choice("ev") };
  const proof = data.evidence!;
  const todo = remaining(proof);
  const same = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));
  const moved = !data.chosen || !same(wanted.solar, stored.solar) || !same(wanted.ev, stored.ev);
  const names: Record<Role, string> = {
    solar: tr("Zon", "Solar"),
    ev: tr("Laden van de auto", "Car charging"),
  };
  const meter = tr("De ingestelde meter", "The configured meter");
  function submit(next: typeof draft, change: boolean) {
    const warning = tr(
      "EMS gaat na de herstart terug naar Alleen meekijken, tot je opnieuw live gaat. Teruggaan naar EMS 0.48 is met deze keuze niet veilig. Doorgaan?",
      "After the restart EMS returns to Watch only until you go live again. Going back to EMS 0.48 is not safe with this choice. Continue?",
    );
    if (!change || window.confirm(warning)) save({ ...next, confirm: change });
  }
  function sources(role: Role, keys: string[]) {
    return keys.map((key) => {
      const match = data.options?.[role]?.find((o) => o.key === key);
      if (match) return match.name || meter;
      return key === "meter" ? "" : tr("Bron ontbreekt", "Source missing");
    }).filter(Boolean).join(" + ");
  }
  const restored = !stored.leading && (!same(stored.solar, ["meter"]) || !same(stored.ev, ["meter"]));
  const unreadable = !!data.broken && !data.chosen;
  const waiting = !!data.pending && !unreadable;
  return (
    <section className="sp sp-flat" aria-label={tr("Waarmee EMS rekent", "What EMS calculates with")} data-testid="device-roles">
      <h3>{tr("Waarmee EMS rekent", "What EMS calculates with")}</h3>
      {unreadable && (
        <p role="alert" className="sp-warn">
          {tr(
            "De keuze van je apparaten is niet leesbaar. De accu regelt zichzelf tot je opnieuw kiest.",
            "Your choice of devices cannot be read. The battery runs itself until you choose again.",
          )}
        </p>
      )}
      <dl className="sp-rows">
        <div><dt>{tr("Net", "Grid")}</dt><dd>{tr("Slimme meter", "Smart meter")}</dd></div>
        <div><dt>{tr("Thuisaccu", "Home battery")}</dt><dd>Indevolt</dd></div>
        {!unreadable && (["solar", "ev"] as Role[]).map((role) => {
          const active = data[role] ?? stored[role];
          const now = sources(role, active);
          const changed = waiting && !same(active, stored[role]);
          if (!now && !changed) return null;
          return <div key={role}><dt>{names[role]}</dt><dd>
            {changed && tr("Nu in gebruik · ", "In use · ")}{now || "—"}
            {changed && <><br />{tr("Na herstart · ", "After restart · ")}
              {sources(role, stored[role]) || "—"}</>}
          </dd></div>;
        })}
      </dl>
      {restored && !waiting && (
        <p>{tr("Je eerdere bronnen zijn bewaard. Na de proefweek kun je ze opnieuw bevestigen.",
               "Your previous sources are saved. Confirm them again after the trial week.")}</p>
      )}
      {waiting ? (
        <p role="status">
          {tr("Je keuze is opgeslagen en geldt na een herstart van EMS.",
              "Your choice is saved and applies after EMS restarts.")}
        </p>
      ) : !data.leading && proof.passed && !unreadable ? (
        <p>{tr("De nieuwe rekenwijze gaf steeds dezelfde uitkomst. Gebruik je hem, dan kun je ook een stekker kiezen voor zon of auto.",
               "The new calculation always gave the same result. When you use it, you can also choose a plug for solar or the car.")}</p>
      ) : !data.leading && !unreadable && (
        <details>
          <summary>{tr("EMS test een nieuwe rekenwijze", "EMS is testing a new calculation")}</summary>
          <p>{tr("De nieuwe rekenwijze draait mee en stuurt niets aan. Je hoeft niets te doen.",
                 "The new calculation runs along and controls nothing. You do not need to do anything.")}</p>
          <small>
            {proof.since ? tr("Gelijk sinds ", "Equal since ") + date(proof.since) + ". " : ""}
            {todo.length > 0 && tr("EMS wacht nog op: ", "EMS is waiting for: ") + todo.join(", ") +
              tr(". Dat komt vanzelf.", ". That happens by itself.")}
          </small>
          {proof.last_difference && (
            <small>{tr("Laatste verschil: ", "Last difference: ") + date(proof.last_difference)}</small>
          )}
        </details>
      )}
      {data.editable && (stored.leading || proof.passed || unreadable) && (
        <fieldset className="sp-form" disabled={busy}>
          {(stored.leading || restored) && (["solar", "ev"] as Role[]).map((role) => {
            const options = data.options?.[role] ?? [];
            if (options.every((o) => o.key === "meter")) return null;
            return (
              <div key={role} role="group" aria-label={names[role]}>
                <b>{names[role]}</b>
                {options.map((o) => (
                  <label className="sp-confirm" key={o.key}>
                    <input
                      type="checkbox"
                      disabled={!!o.issue && !draft[role].includes(o.key)}
                      checked={draft[role].includes(o.key)}
                      onChange={(e) => edit({
                        ...draft,
                        [role]: e.target.checked ? [...draft[role], o.key] : draft[role].filter((x) => x !== o.key),
                      })}
                    />
                    {o.name || meter}
                    {o.issue === "power_required" && tr(" · Actueel vermogen in watt nodig", " · Live power in watts required")}
                    {o.issue === "duplicate_link" && tr(" · Verwijder de dubbele koppeling", " · Remove the duplicate link")}
                    {o.issue === "relink_required" && tr(" · Controleer de koppeling", " · Check connection")}
                  </label>
                ))}
              </div>
            );
          })}
          {stored.leading && moved && (
            <button
              type="button"
              className="sp-primary"
              disabled={!wanted.solar.length || !wanted.ev.length}
              onClick={() => submit(wanted, true)}
            >
              {tr("Keuze opslaan", "Save choice")}
            </button>
          )}
          {stored.leading || unreadable ? (
            <button
              type="button"
              className={unreadable ? "sp-primary" : undefined}
              onClick={() => submit(
                { leading: false, solar: ["meter"], ev: ["meter"] },
                !data.chosen || !same(stored.solar, ["meter"]) || !same(stored.ev, ["meter"]),
              )}
            >
              {tr("Terug naar de oude rekenwijze", "Back to the old calculation")}
            </button>
          ) : (
            <button type="button" className="sp-primary"
              disabled={restored && (!wanted.solar.length || !wanted.ev.length)}
              onClick={() => submit({ ...(restored ? wanted : stored), leading: true }, restored)}>
              {tr("Nieuwe rekenwijze gebruiken", "Use the new calculation")}
            </button>
          )}
        </fieldset>
      )}
      {note && <p role="alert" className="sp-warn">{note}</p>}
    </section>
  );
}

/** Is there something to show under "What EMS calculates with"? */
export function useRolesState(): "" | "ok" | "broken" {
  const [state, set] = useState<"" | "ok" | "broken">("");
  useEffect(() => {
    let active = true;
    apiFetch("/api/roles").then((r) => (r.ok ? r.json() : null)).then((d: Roles | null) => {
      if (active && d?.available && d.evidence) set(d.broken && !d.chosen ? "broken" : d.editable || d.broken ? "ok" : "");
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);
  return state;
}

export function DeviceRoles() {
  const [data, set] = useState<Roles>(),
    [busy, wait] = useState(false),
    [note, tell] = useState("");
  async function load() {
    try {
      const r = await apiFetch("/api/roles");
      if (r.ok) set(await r.json());
    } catch {
      // The list of devices above already says when EMS cannot be reached.
    }
  }
  useEffect(() => void load(), []);
  if (!data?.available || !data.evidence) return null;
  // Someone who cannot choose only needs to know it when something is wrong.
  if (!data.editable && !data.broken) return null;
  return (
    <RolesView
      data={data}
      busy={busy}
      note={note}
      save={async (choice) => {
        wait(true);
        tell("");
        try {
          const r = await apiFetch("/api/settings/roles", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(choice),
          });
          const code = r.ok ? "" : (await r.json().catch(() => ({}))).detail;
          if (code === "restart_first")
            tell(tr("Je hebt een adres gewijzigd. Herstart EMS en laat de vergelijking opnieuw lopen.",
                    "You changed an address. Restart EMS and let the comparison run again."));
          else if (code === "duplicate_link")
            tell(tr("Verwijder eerst de dubbele koppeling.", "Remove the duplicate link first."))
          else if (code === "power_required" || code === "relink_required")
            tell(tr("Controleer of de stekker gekoppeld is en vermogen meet.",
                    "Check that the plug is linked and measures power."))
          else if (!r.ok) tell(tr("Niet opgeslagen. Probeer opnieuw.", "Not saved. Try again."));
          else window.dispatchEvent(new Event("ems:restart-needed"));
          await load();
        } catch {
          tell(tr("Geen verbinding met EMS.", "Unable to reach EMS."));
        } finally {
          wait(false);
        }
      }}
    />
  );
}
