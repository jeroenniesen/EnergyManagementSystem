import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { watts } from "./power";
import { Icon } from "./icons";
import { pollVisible } from "./pollVisible";
import "./smartPlugs.css";

type Period = "now" | "day" | "week" | "month" | "year";
type Platform = "homewizard" | "shelly" | "matter" | "ha";
type Purpose = "appliance" | "car" | "solar";
type Source = {
  id: string;
  name: string;
  watts: number | null;
  kwh: number | null;
  used: boolean;
  usable: boolean;
  linked?: string;
};
type Draft = {
  id: string;
  name: string;
  kind: string;
  room: string;
  parent: string;
  purpose: Purpose;
  switching: boolean;
};
type Device = Draft & {
  platform: Platform;
  value: number | null;
  watts: number | null;
  cost: number | null;
  estimated: boolean;
  partial: boolean;
  offline: boolean;
  credential_error?: boolean;
  archived?: boolean;
  series: { label: string; value: number }[];
};
type Report = {
  editable: boolean;
  devices: Device[];
  others?: Device[];
  house: number | null;
  other: number | null;
  conflict: boolean;
  parents: { id: string; name: string }[];
  kinds: { id: string; nl: string; en: string }[];
};
type ResponseBody = {
  options?: Source[];
  confirm?: boolean;
  password?: boolean;
  watts?: number | null;
  kwh?: number | null;
  id?: string;
  restart_required?: boolean;
};
const names = {
  homewizard: "HomeWizard",
  shelly: "Shelly",
  matter: "Matter",
  ha: "Home Assistant",
};
const changed = "ems-plugs-updated";
const display = (n: number | null | undefined, unit = "kWh") =>
  n == null || unit === "W"
    ? watts(n)
    : n.toLocaleString(locale(), {
        maximumFractionDigits: 2,
      }) +
      " " +
      unit;
const palette = [
  "var(--accent)",
  "var(--winter)",
  "#d99835",
  "#9976cc",
  "#d56e86",
];
export function PlugIcon() {
  return (
    <svg
      width="22"
      height="22"
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeWidth="1.8"
    >
      <path d="M8 3v5m8-5v5M5 8h14v4a7 7 0 1 1-14 0ZM12 19v3" />
    </svg>
  );
}

function useData(period: Period, anchor?: string) {
  const [data, set] = useState<Report>(),
    [error, fail] = useState(false),
    [revision, reload] = useState(0);
  useEffect(() => {
    let active = true;
    set(undefined);
    const update = () => reload((x) => x + 1);
    async function load() {
      try {
        const r = await apiFetch(
          "/api/plugs?period=" +
            period +
            (anchor ? "&date=" + encodeURIComponent(anchor) : ""),
        );
        if (!r.ok) throw Error();
        const d = await r.json();
        if (!Array.isArray(d?.devices) || !Array.isArray(d?.kinds))
          throw Error();
        if (active) {
          set(d);
          fail(false);
        }
      } catch {
        if (active) {
          fail(true);
        }
      }
    }
    const stop = pollVisible(load, 60_000, {
      now: document.visibilityState !== "hidden",
    });
    window.addEventListener(changed, update);
    return () => {
      active = false;
      stop();
      window.removeEventListener(changed, update);
    };
  }, [period, revision, anchor]);
  return { data, error };
}

export function SmartPlugs({
  mode = "insights",
  initial = "day",
  anchor,
  close,
  platform,
  plug = "",
  relinking = false,
  done,
}: {
  mode?: "add" | "manage" | "setup" | "today" | "insights";
  initial?: Period;
  anchor?: string;
  close?: () => void;
  platform?: Platform;
  /** The plug to manage, in mode "manage". */
  plug?: string;
  relinking?: boolean;
  /** Called after saving or cancelling, for a screen that only wants the wizard. */
  done?: (message: string) => void;
}) {
  const [period, choose] = useState<Period>(
    mode === "insights" ? initial : "now",
  );
  const [focus, show] = useState(plug),
    [edit, editing] = useState(mode === "manage");
  const { data, error } = useData(period, anchor);
  const [add, adding] = useState(mode === "add");
  const compact = mode === "today" || mode === "setup";
  const [expanded, expand] = useState(!compact);
  const [saved, notice] = useState("");
  const unit = period === "now" ? "W" : "kWh";
  const list = data?.devices ?? [];
  const others = (data?.others ?? []).filter((x) => !x.archived);
  const device = [...list, ...others].find((x) => x.id === focus);
  function finish(msg = "") {
    if (done) {
      if (msg) window.dispatchEvent(new Event(changed));
      done(msg);
      return;
    }
    adding(false);
    editing(false);
    show("");
    notice(msg);
    if (msg) {
      window.dispatchEvent(new Event(changed));
      if (!anchor) choose("now");
      expand(true);
    }
    if (!msg) close?.();
  }
  if (!data)
    return compact ? null : (
      <div role="status">
        {error
          ? tr("Apparaten niet bereikbaar", "Appliances unavailable")
          : tr("Apparaten ophalen…", "Loading appliances…")}
        {(close || done) && (
          <button type="button" onClick={() => finish()}>
            {tr("Terug", "Back")}
          </button>
        )}
      </div>
    );
  if (compact && !list.length && !(mode === "setup" && others.length)) return null;
  if (add || edit)
    return (
      <div className="sp">
        {data.editable && (!edit || device) ? (
          <Wizard
            key={device?.id ?? "new"}
            data={data}
            current={edit ? device : undefined}
            first={platform}
            relinking={relinking}
            finish={finish}
          />
        ) : (
          <p>
            {tr(
              "Koppel thuis als beheerder met live metingen.",
              "Link at home as an administrator with live readings.",
            )}
            <button type="button" onClick={() => finish()}>
              {tr("Terug", "Back")}
            </button>
          </p>
        )}
      </div>
    );
  const unmet = data.conflict;
  return (
    <section className="sp" aria-label={tr("Apparaten", "Appliances")}>
      {error && (
        <p role="status">
          {tr(
            "Bijwerken mislukt. Je ziet de laatste meting.",
            "Refresh failed. Showing the last reading.",
          )}
        </p>
      )}
      {saved && <p role="status">{saved}</p>}
      {compact && (
        <button
          type="button"
          className="sp-line"
          aria-expanded={expanded}
          onClick={() => expand(!expanded)}
        >
          <PlugIcon />
          <strong>
            {tr("Apparaten", "Appliances")} · {list.length}
          </strong>
          <span>{expanded ? "−" : "+"}</span>
        </button>
      )}
      {expanded && (
        <>
          {!compact && (
            <h3>{tr("Verbruik per apparaat", "Appliance usage")}</h3>
          )}
          {!anchor && (
            <div className="sp-tabs">
              {(["now", "day", "week", "month", "year"] as Period[]).map(
                (p, i) => (
                  <button
                    type="button"
                    key={p}
                    aria-pressed={p === period}
                    onClick={() => choose(p)}
                  >
                    {
                      [
                        tr("Nu", "Now"),
                        tr("Vandaag", "Today"),
                        tr("Week", "Week"),
                        tr("Maand", "Month"),
                        tr("Jaar", "Year"),
                      ][i]
                    }
                  </button>
                ),
              )}
            </div>
          )}
          {list.length > 0 ? (
            <>
              <div className="sp-sum">
                <span>{tr("In huis", "In the home")}</span>
                <strong>{display(data.house, unit)}</strong>
              </div>
              {unmet ? (
                <p role="status">
                  {tr(
                    "De metingen sluiten niet aan. Controleer de bronnen en tijdvakken.",
                    "Measurements do not match. Check sources and time windows.",
                  )}
                </p>
              ) : (
                data.other != null &&
                !!data.house && (
                  <div className="sp-bar" aria-hidden="true">
                    {list.map(
                      (x, i) =>
                        x.value != null &&
                        x.value > 0 && (
                          <i
                            key={x.id}
                            style={{
                              width: (100 * x.value!) / data.house! + "%",
                              background: palette[i % 5],
                            }}
                          />
                        ),
                    )}
                  </div>
                )
              )}
              {list.map((d, i) => (
                <div key={d.id}>
                  <button
                    type="button"
                    className="sp-line"
                    aria-expanded={focus === d.id}
                    onClick={() => show(focus === d.id ? "" : d.id)}
                  >
                    <i style={{ background: palette[i % 5] }} />
                    <span>
                      <b>{d.name}</b>
                      <small>
                        {[
                          d.room,
                          d.archived
                            ? tr("Verwijderd", "Removed")
                            : d.credential_error
                            ? tr("Toegang ontbreekt", "Access unavailable")
                            : d.offline
                              ? "Offline"
                              : "",
                          d.partial ? tr("Onvolledig", "Partial") : "",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </small>
                    </span>
                    <b>
                      {d.estimated ? "≈ " : ""}
                      {display(d.value, unit)}
                    </b>
                    <Icon name="next" />
                  </button>
                  {d.id === focus && (
                    <div className="sp-detail">
                      <b>
                        {names[d.platform]} · {display(d.watts, "W")}
                      </b>
                      {d.value == null && (
                        <p>
                          {d.offline
                            ? tr("Geen recente meting.", "No recent reading.")
                            : tr(
                                "Nog geen meting voor deze periode.",
                                "No measurement for this period yet.",
                              )}
                        </p>
                      )}
                      {d.series.length > 0 && (
                        <div className="sp-chart">
                          {d.series.map((x) => (
                            <span key={x.label}>
                              <i
                                style={{
                                  height: Math.max(
                                    1,
                                    (60 * x.value) /
                                      Math.max(
                                        0.000001,
                                        ...d.series.map((y) => y.value),
                                      ),
                                  ),
                                }}
                              />
                              {d.series.length <= 8 ? x.label : ""}
                            </span>
                          ))}
                        </div>
                      )}
                      {d.estimated && (
                        <p>
                          {tr(
                            "Geschat uit vermogen of verdeeld over een meetgat.",
                            "Estimated from power readings or spread over a measurement gap.",
                          )}
                        </p>
                      )}
                      {d.cost != null && (
                        <p>
                          {tr("Tariefwaarde", "At import prices")} ≈{" "}
                          {d.cost.toLocaleString(locale(), {
                            style: "currency",
                            currency: "EUR",
                          })}
                        </p>
                      )}
                      {data.editable && !d.archived && (
                        <button type="button" onClick={() => editing(true)}>
                          {tr("Stekker beheren", "Manage plug")}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ))}
              {data.other != null && (
                <div className="sp-sum">
                  <span>{tr("Overig in huis", "Other home use")}</span>
                  <b>{display(data.other, unit)}</b>
                </div>
              )}
              <small>
                {tr(
                  "Zonder auto en acculaden. Een stekker verklaart een deel van het huisverbruik. Ontbrekende metingen blijven onder Overig.",
                  "Excludes EV and battery charging. Plug readings are part of home use. Gaps remain under Other.",
                )}
              </small>
            </>
          ) : (
            <p>
              {tr(
                "Zie wat de vaatwasser of droger verbruikt met een slimme stekker.",
                "Use a smart plug to see how much your dishwasher or dryer uses.",
              )}
            </p>
          )}
          {data.editable &&
            others.map((d) => (
              <button
                type="button"
                className="sp-line"
                key={d.id}
                onClick={() => {
                  show(d.id);
                  editing(true);
                }}
              >
                <span>
                  <b>{d.name}</b>
                  <small>
                    {d.credential_error
                      ? tr("Toegang ontbreekt", "Access unavailable")
                      : d.purpose === "car"
                        ? tr("Auto · telt niet mee als apparaat", "Car · not counted as an appliance")
                        : tr("Zonnepanelen · telt niet mee als apparaat", "Solar panels · not counted as an appliance")}
                  </small>
                </span>
                <Icon name="next" />
              </button>
            ))}
          {data.editable && mode !== "setup" && (
            <button
              type="button"
              className="sp-primary"
              onClick={() => {
                show("");
                adding(true);
              }}
            >
              ＋ {tr("Slimme stekker toevoegen", "Add smart plug")}
            </button>
          )}
          {mode === "add" && (
            <button type="button" onClick={close}>
              {tr("Klaar", "Done")}
            </button>
          )}
        </>
      )}
    </section>
  );
}

/** What to check when a brand gives no result. */
function nothing(platform: Platform): string {
  return {
    shelly: tr("Zit de stekker in het stopcontact en staat hij in de Shelly-app op je wifi? EMS moet op hetzelfde netwerk zitten.",
               "Is the plug powered and on your Wi-Fi in the Shelly app? EMS has to be on the same network."),
    homewizard: tr("Zet in de HomeWizard-app de lokale API van de Energy Socket aan. EMS moet op hetzelfde netwerk zitten.",
                   "Turn on the local API of the Energy Socket in the HomeWizard app. EMS has to be on the same network."),
    matter: tr("Deel de stekker eerst met de Matter Server op de EMS-computer.",
               "First share the plug with the Matter Server on the EMS computer."),
    ha: tr("Home Assistant heeft een sensor in watt of kWh nodig die de laatste tien minuten is bijgewerkt.",
           "Home Assistant needs a sensor in watts or kWh that was updated in the last ten minutes."),
  }[platform];
}

function Wizard({
  data,
  current,
  first,
  relinking = false,
  finish,
}: {
  data: Report;
  current?: Device;
  first?: Platform;
  relinking?: boolean;
  finish: (msg?: string) => void;
}) {
  const [step, go] = useState(current && !relinking ? 4 : 0),
    [platform, via] = useState<Platform>(current?.platform ?? first ?? "homewizard");
  const [options, set] = useState<Source[]>([]),
    [reading, read] = useState<ResponseBody>({});
  const [draft, update] = useState<Draft>({
    id: current?.id ?? "",
    name: current?.name ?? "",
    room: current?.room ?? "",
    kind: current?.kind ?? "other",
    parent: current?.parent ?? "",
    purpose: current?.purpose ?? "appliance",
    switching: current?.switching ?? false,
  });
  // Set while an existing plug gets new access or is replaced. Its name and history stay.
  const [target, relink] = useState(relinking ? (current?.id ?? "") : "");
  const [password, type] = useState(""),
    [removing, remove] = useState(false);
  const [busy, wait] = useState(false),
    [error, fail] = useState(""),
    [group, select] = useState(0);
  const [distinct, confirmDistinct] = useState(false);
  // With a hardware address EMS notices a double link itself. Without one, only the resident can.
  const mixed =
    !current && [...data.devices, ...(data.others ?? [])].some((d) => d.platform !== platform);
  async function send(action: string, p = platform, id = draft.id, extra = {}) {
    wait(true);
    fail("");
    try {
      const r = await apiFetch("/api/settings/plugs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          platform: p,
          ...draft,
          id,
          target,
          ...(action === "check" ? { password } : {}),
          ...extra,
        }),
      });
      if (!r.ok) {
        const code = (await r.json().catch(() => ({}))).detail;
        fail(
          code === "wrong_password"
            ? tr("Dit wachtwoord klopt niet.", "That password is not correct.")
            : code === "identity_unverified"
              ? tr("EMS kan de stekker niet herkennen. Controleer de toegang en probeer opnieuw.",
                   "EMS cannot identify the plug. Check access and try again.")
            : code === "duplicate"
              ? tr("Deze stekker is al gekoppeld. Verwijder eerst de dubbele koppeling.",
                   "This plug is already linked. Remove the duplicate connection first.")
            : code === "in_role"
              ? tr(
                  "EMS rekent met deze stekker. Kies eerst een andere bron bij Alle apparaten.",
                  "EMS calculates with this plug. First choose another source under All devices.",
                )
            : r.status === 409
            ? tr(
                "Controleer de stekker opnieuw. Deze keuze is verlopen of al gekoppeld.",
                "Check again. This choice expired or was linked already.",
              )
            : r.status === 429
              ? tr(
                  "Even wachten en opnieuw proberen.",
                  "Wait a moment and retry.",
                )
              : tr(
                  "Controleer de verbinding en probeer opnieuw.",
                  "Check the connection and try again.",
                ),
        );
        return;
      }
      const result: ResponseBody = await r.json();
      if (result.restart_required) window.dispatchEvent(new Event("ems:restart-needed"));
      if (action === "discover" || result.options) {
        type("");
        confirmDistinct(false);
        set(result.options ?? []);
        go(1);
      } else if (action === "check") {
        update({ ...draft, id });
        read(result);
        if (!result.password) type("");
        go(2);
      } else
        finish(
          action === "remove"
            ? tr("Stekker verwijderd", "Plug removed")
            : result.restart_required
              ? tr(
                  "Gekoppeld. Herstart EMS. Daarna kijkt EMS alleen mee tot je opnieuw live gaat.",
                  "Linked. Restart EMS. After that EMS only watches until you go live again.",
                )
              : draft.name + tr(" · Opgeslagen", " · Saved"),
        );
    } catch {
      fail(tr("Geen verbinding met EMS.", "Unable to reach EMS."));
    } finally {
      wait(false);
    }
  }
  const replacing = !!target;
  // A new step replaces the button that had the focus, and can start above the visible part.
  const top = useRef<HTMLElement>(null),
    seen = useRef(-1);
  useEffect(() => {
    if (seen.current !== -1 || current) top.current?.focus();
    seen.current = step;
  }, [step]);
  return (
    <fieldset disabled={busy} className="sp-form">
      <div className="sp-sum">
        <b ref={top} tabIndex={-1}>
          {replacing
            ? tr("Opnieuw koppelen: ", "Link again: ") + current?.name
            : current
            ? current.name + tr(" beheren", ": manage")
            : tr("Stap ", "Step ") + (step + 1) + " / 5"}
        </b>
        <button type="button" onClick={() => finish()}>
          {tr("Annuleer", "Cancel")}
        </button>
      </div>
      {step === 0 && (
        <>
          <h3>{tr("Hoe wil je verbinden?", "How do you want to connect?")}</h3>
          {(["shelly", "homewizard", "matter", "ha"] as Platform[]).map((p, i) => (
            <button
              className="sp-line"
              type="button"
              key={p}
              onClick={() => {
                via(p);
                void send("discover", p);
              }}
            >
              <PlugIcon />
              <span>
                <b>{names[p]}</b>
                <small>
                  {
                    [
                      tr(
                        "Gen2 en nieuwer, zoals de Plug S Gen3",
                        "Gen2 and newer, such as the Plug S Gen3",
                      ),
                      tr(
                        "Energy Socket op je thuisnetwerk",
                        "Energy Socket on your network",
                      ),
                      tr(
                        "Aqara en andere stekkers via lokale Matter Server",
                        "Aqara and other plugs via local Matter Server",
                      ),
                      tr(
                        "Kies één bestaande sensor per stekker",
                        "Choose one existing sensor per plug",
                      ),
                    ][i]
                  }
                </small>
              </span>
              <Icon name="next" />
            </button>
          ))}
          <small>
            {tr(
              "EMS schakelt nooit zelf. Kies één bron per stekker.",
              "EMS never switches by itself. Choose one source per plug.",
            )}
          </small>
        </>
      )}
      {step === 1 && (
        <>
          <h3>{names[platform]}</h3>
          {!options.length && (
            <>
              <p>{tr("Geen stekkers gevonden.", "No plugs found.")}</p>
              <small>{nothing(platform)}</small>
            </>
          )}
          {options.map((o) => (
            <button
              type="button"
              className="sp-line"
              key={o.id}
              disabled={
                !o.usable || (o.linked ? o.linked !== target : o.used)
              }
              onClick={() => void send("check", platform, o.id)}
            >
              <span>
                <b>{o.name}</b>
                <small>
                  {o.linked && o.linked === target
                    ? tr("Deze stekker", "This plug")
                    : o.used
                    ? tr("Al gekoppeld", "Already linked")
                    : !o.usable
                      ? tr("Geen energiemeting", "No energy readings")
                      : o.watts != null
                        ? display(o.watts, "W")
                        : o.kwh != null
                          ? display(o.kwh)
                          : platform === "shelly"
                            ? tr("Wachtwoord nodig", "Password needed")
                            : tr("Toegang vragen", "Request access")}
                </small>
              </span>
              <Icon name="next" />
            </button>
          ))}
          <button type="button" onClick={() => void send("discover")}>
            {tr("Opnieuw zoeken", "Search again")}
          </button>
        </>
      )}
      {step === 2 && (
        <>
          <h3>{options.find((o) => o.id === draft.id)?.name}</h3>
          {reading.password ? (
            <form
              className="sp-form"
              onSubmit={(e) => {
                e.preventDefault();
                void send("check");
              }}
            >
              <label>
                {tr("Wachtwoord uit de Shelly-app", "Password from the Shelly app")}
                <input
                  type="password"
                  autoComplete="off"
                  maxLength={128}
                  value={password}
                  onChange={(e) => type(e.target.value)}
                />
              </label>
              <button className="sp-primary" type="submit" disabled={!password}>
                {tr("Verbinden", "Connect")}
              </button>
            </form>
          ) : reading.confirm ? (
            <>
              <p>
                {tr(
                  "Druk op de knop van de Energy Socket en controleer binnen 30 seconden opnieuw.",
                  "Press the Energy Socket button, then check again within 30 seconds.",
                )}
              </p>
              <button
                className="sp-primary"
                type="button"
                onClick={() => void send("check")}
              >
                {tr("Bevestiging controleren", "Check approval")}
              </button>
            </>
          ) : (
            <>
              <p>{tr("De verbinding werkt. De stekker meet nu:", "The connection works. The plug now reads:")}</p>
              <dl className="sp-rows">
                <div><dt>{tr("Vermogen", "Power")}</dt><dd>{display(reading.watts, "W")}</dd></div>
                <div>
                  <dt>{tr("Meterstand", "Meter reading")}</dt>
                  <dd>{reading.kwh != null ? display(reading.kwh)
                    : tr("geschat uit vermogen", "estimated from power")}</dd>
                </div>
              </dl>
              <button
                type="button"
                className="sp-primary"
                onClick={() => (replacing ? void send("relink") : go(3))}
              >
                {replacing
                  ? tr("Koppelen en geschiedenis houden", "Link and keep history")
                  : tr("Kies het apparaat", "Choose appliance")}
              </button>
            </>
          )}
        </>
      )}
      {step === 3 && (
        <>
          <h3>{tr("Wat is er aangesloten?", "What is plugged in?")}</h3>
          {([
            ["solar", tr("Zonnepanelen", "Solar panels")],
            ["car", tr("Auto", "Car")],
          ] as [Purpose, string][]).map(([purpose, name]) => (
            <button
              type="button"
              className="sp-line"
              key={purpose}
              onClick={() => {
                update({ ...draft, kind: "other", name, purpose });
                go(4);
              }}
            >
              {name}
              <Icon name="next" />
            </button>
          ))}
          <b>{tr("Of een apparaat", "Or an appliance")}</b>
          <div className="sp-grid">
            {[
              tr("Keuken", "Kitchen"),
              tr("Was & huis", "Laundry & home"),
              tr("Wonen & werk", "Living & work"),
              tr("Klimaat & tuin", "Climate & garden"),
            ].map((x, i) => (
              <button
                type="button"
                key={x}
                aria-pressed={group === i}
                onClick={() => select(i)}
              >
                {x}
              </button>
            ))}
          </div>
          {data.kinds
            .filter((k, i) => Math.floor(i / 7) === group || k.id === "other")
            .map((k) => (
              <button
                type="button"
                className="sp-line"
                key={k.id}
                onClick={() => {
                  update({
                    ...draft,
                    kind: k.id,
                    purpose: "appliance",
                    name: k.id === "other" ? "" : tr(k.nl, k.en),
                  });
                  go(4);
                }}
              >
                {tr(k.nl, k.en)}
                <Icon name="next" />
              </button>
            ))}
        </>
      )}
      {step === 4 && (
        <>
          {(["name", "room"] as const).map((f) => (
            <label key={f}>
              {f === "name" ? tr("Naam", "Name") : tr("Ruimte (mag leeg blijven)", "Room (optional)")}
              <input
                value={draft[f]}
                maxLength={40}
                onChange={(e) => update({ ...draft, [f]: e.target.value })}
              />
            </label>
          ))}
          <label>
            {tr("Wat meet deze stekker?", "What does this plug measure?")}
            <select
              value={draft.purpose}
              onChange={(e) => update({ ...draft, purpose: e.target.value as Purpose })}
            >
              <option value="appliance">{tr("Een apparaat", "An appliance")}</option>
              <option value="car">{tr("Het laden van de auto", "Charging the car")}</option>
              <option value="solar">{tr("Zonnepanelen", "Solar panels")}</option>
            </select>
          </label>
          <label className="sp-confirm">
            <input
              type="checkbox"
              checked={draft.switching}
              onChange={(e) => update({ ...draft, switching: e.target.checked })}
            />
            {tr(
              "In EMS aan en uit kunnen zetten",
              "Allow switching on and off in EMS",
            )}
          </label>
          {!!data.parents.length && (
            <label>
              {tr("Gemeten door", "Measured by")}
              <select
                value={draft.parent}
                onChange={(e) => update({ ...draft, parent: e.target.value })}
              >
                <option value="">
                  {tr("Huis · geen tussenmeter", "Home · no submeter")}
                </option>
                {data.parents.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {mixed && (
            <label className="sp-confirm">
              <input
                type="checkbox"
                checked={distinct}
                onChange={(e) => confirmDistinct(e.target.checked)}
              />
              {tr(
                "Deze stekker is niet al via een ander platform gekoppeld.",
                "This plug isn't linked through another platform.",
              )}
            </label>
          )}
          {draft.purpose !== "appliance" && (
            <small>
              {tr("Telt niet mee in Verbruik per apparaat.", "Does not count in Appliance usage.")}
            </small>
          )}
          <button
            className="sp-primary"
            type="button"
            disabled={!draft.name.trim() || (mixed && !distinct)}
            onClick={() => void send(current ? "edit" : "save")}
          >
            {tr("Opslaan", "Save")}
          </button>
          {current && !removing && (
            <>
              <button
                type="button"
                onClick={() => {
                  relink(current.id);
                  go(0);
                }}
              >
                {tr("Opnieuw koppelen of vervangen", "Link again or replace")}
              </button>
              <button type="button" onClick={() => remove(true)}>
                {tr("Verwijderen", "Remove")}
              </button>
            </>
          )}
          {current && removing && (
            <div role="group" aria-label={tr("Verwijderen", "Remove")} className="sp-form">
              <b>{tr("Wat doen we met de meetgeschiedenis?", "What about the measurement history?")}</b>
              <button type="button" onClick={() => void send("remove", platform, current.id, { keep_history: true })}>
                {tr("Stekker weg, geschiedenis houden", "Remove plug, keep history")}
              </button>
              <button type="button" className="sp-danger" onClick={() => void send("remove", platform, current.id)}>
                {tr("Alles verwijderen", "Remove everything")}
              </button>
              <button type="button" onClick={() => remove(false)}>
                {tr("Toch niet", "Never mind")}
              </button>
            </div>
          )}
        </>
      )}
      {busy && <p role="status">{tr("Even geduld…", "One moment…")}</p>}
      {error && (
        <p role="alert" className="sp-warn">
          {error}{" "}
          {step === 0 &&
            (platform === "matter"
              ? tr(
                  "Deel de stekker eerst met de Matter Server op de EMS-computer.",
                  "First share the plug with the Matter Server on the EMS computer.",
                )
              : platform === "ha"
                ? tr(
                    "Koppel Home Assistant bij Slimme apparaten.",
                    "Link Home Assistant under Smart appliances.",
                  )
                : "")}
        </p>
      )}
      {step > 0 && (!current || replacing) && (
        <button
          type="button"
          onClick={() => {
            fail("");
            type("");
            go(step - 1);
          }}
        >
          ‹ {tr("Terug", "Back")}
        </button>
      )}
    </fieldset>
  );
}
