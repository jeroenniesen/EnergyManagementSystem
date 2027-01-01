import { useEffect, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import { Icon } from "./icons";
import { pollVisible } from "./pollVisible";
import "./smartPlugs.css";

type Period = "now" | "day" | "week" | "month" | "year";
type Platform = "homewizard" | "matter" | "ha";
type Source = {
  id: string;
  name: string;
  watts: number | null;
  kwh: number | null;
  used: boolean;
  usable: boolean;
};
type Draft = {
  id: string;
  name: string;
  kind: string;
  room: string;
  parent: string;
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
  series: { label: string; value: number }[];
};
type Report = {
  editable: boolean;
  devices: Device[];
  house: number | null;
  other: number | null;
  conflict: boolean;
  parents: { id: string; name: string }[];
  kinds: { id: string; nl: string; en: string }[];
};
type ResponseBody = {
  options?: Source[];
  confirm?: boolean;
  watts?: number | null;
  kwh?: number | null;
  id?: string;
};
const names = {
  homewizard: "HomeWizard",
  matter: "Matter",
  ha: "Home Assistant",
};
const changed = "ems-plugs-updated";
const display = (n: number | null | undefined, unit = "kWh") =>
  n == null
    ? "—"
    : n.toLocaleString(locale(), {
        maximumFractionDigits: unit === "W" ? 0 : 2,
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
}: {
  mode?: "add" | "setup" | "today" | "insights";
  initial?: Period;
  anchor?: string;
  close?: () => void;
}) {
  const [period, choose] = useState<Period>(
    mode === "insights" ? initial : "now",
  );
  const [focus, show] = useState(""),
    [edit, editing] = useState(false);
  const { data, error } = useData(period, anchor);
  const [add, adding] = useState(mode === "add");
  const compact = mode === "today" || mode === "setup";
  const [expanded, expand] = useState(!compact);
  const [saved, notice] = useState("");
  const unit = period === "now" ? "W" : "kWh";
  const list = data?.devices ?? [];
  const device = list.find((x) => x.id === focus);
  function finish(msg = "") {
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
        {close && (
          <button type="button" onClick={close}>
            {tr("Terug", "Back")}
          </button>
        )}
      </div>
    );
  if (compact && !list.length) return null;
  if (add || edit)
    return (
      <div className="sp">
        {data.editable ? (
          <Wizard
            key={device?.id ?? "new"}
            data={data}
            current={edit ? device : undefined}
            finish={finish}
          />
        ) : (
          <p>
            {tr(
              "Koppel thuis als beheerder met live metingen.",
              "Pair at home as an administrator with live readings.",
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
                          d.credential_error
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
                      {data.editable && (
                        <button type="button" onClick={() => editing(true)}>
                          {tr("Apparaat beheren", "Manage appliance")}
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
                "Zie wat de vaatwasser of droger verbruikt met een smart plug.",
                "Use a smart plug to see how much your dishwasher or dryer uses.",
              )}
            </p>
          )}
          {data.editable && mode !== "setup" && (
            <button
              type="button"
              className="sp-primary"
              onClick={() => {
                show("");
                adding(true);
              }}
            >
              ＋ {tr("Smart plug toevoegen", "Add smart plug")}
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

function Wizard({
  data,
  current,
  finish,
}: {
  data: Report;
  current?: Device;
  finish: (msg?: string) => void;
}) {
  const [step, go] = useState(current ? 4 : 0),
    [platform, via] = useState<Platform>(current?.platform ?? "homewizard");
  const [options, set] = useState<Source[]>([]),
    [reading, read] = useState<ResponseBody>({});
  const [draft, update] = useState<Draft>({
    id: current?.id ?? "",
    name: current?.name ?? "",
    room: current?.room ?? "",
    kind: current?.kind ?? "other",
    parent: current?.parent ?? "",
  });
  const [busy, wait] = useState(false),
    [error, fail] = useState(""),
    [group, select] = useState(0);
  const [distinct, confirmDistinct] = useState(false);
  const mixed = !current && data.devices.some((d) => d.platform !== platform);
  async function send(action: string, p = platform, id = draft.id) {
    wait(true);
    fail("");
    try {
      const r = await apiFetch("/api/settings/plugs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, platform: p, ...draft, id }),
      });
      if (!r.ok) {
        fail(
          r.status === 409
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
      if (action === "discover") {
        confirmDistinct(false);
        set(result.options ?? []);
        go(1);
      } else if (action === "check") {
        update({ ...draft, id });
        read(result);
        go(2);
      } else
        finish(
          action === "remove"
            ? tr("Stekker verwijderd", "Plug removed")
            : draft.name + tr(" · Opgeslagen", " · Saved"),
        );
    } catch {
      fail(tr("Geen verbinding met EMS.", "Unable to reach EMS."));
    } finally {
      wait(false);
    }
  }
  return (
    <fieldset disabled={busy} className="sp-form">
      <div className="sp-sum">
        <b>
          {current
            ? tr("Beheren", "Manage")
            : tr("Stap ", "Step ") + (step + 1) + " / 5"}
        </b>
        <button type="button" onClick={() => finish()}>
          {tr("Annuleer", "Cancel")}
        </button>
      </div>
      {step === 0 && (
        <>
          <h3>{tr("Hoe wil je verbinden?", "How do you want to connect?")}</h3>
          {(["homewizard", "matter", "ha"] as Platform[]).map((p, i) => (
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
              "EMS meet alleen. Kies één bron per stekker.",
              "EMS only measures. Choose one source per plug.",
            )}
          </small>
        </>
      )}
      {step === 1 && (
        <>
          <h3>{names[platform]}</h3>
          {!options.length && (
            <p>{tr("Geen stekkers gevonden.", "No plugs found.")}</p>
          )}
          {options.map((o) => (
            <button
              type="button"
              className="sp-line"
              key={o.id}
              disabled={o.used || !o.usable}
              onClick={() => void send("check", platform, o.id)}
            >
              <span>
                <b>{o.name}</b>
                <small>
                  {o.used
                    ? tr("Al gekoppeld", "Already paired")
                    : !o.usable
                      ? tr("Geen energiemeting", "No energy readings")
                      : o.watts != null
                        ? display(o.watts, "W")
                        : o.kwh != null
                          ? display(o.kwh)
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
          {reading.confirm ? (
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
              <p>
                {reading.watts != null && display(reading.watts, "W")}{" "}
                {reading.kwh != null
                  ? " · " + tr("Teller ", "Meter ") + display(reading.kwh)
                  : tr(" · kWh wordt geschat", " · kWh is estimated")}
              </p>
              <button
                type="button"
                className="sp-primary"
                onClick={() => go(3)}
              >
                {tr("Kies het apparaat", "Choose appliance")}
              </button>
            </>
          )}
        </>
      )}
      {step === 3 && (
        <>
          <h3>{tr("Wat is er aangesloten?", "What is plugged in?")}</h3>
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
              {f === "name" ? tr("Naam", "Name") : tr("Ruimte", "Room")}
              <input
                value={draft[f]}
                maxLength={40}
                onChange={(e) => update({ ...draft, [f]: e.target.value })}
              />
            </label>
          ))}
          {!!data.parents.length && (
            <label>
              {tr("Waar wordt dit al gemeten?", "Already measured by")}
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
          <small>
            {tr(
              "De meting telt één keer mee in het huisverbruik.",
              "This reading counts once in home use.",
            )}
          </small>
          <button
            className="sp-primary"
            type="button"
            disabled={!draft.name.trim() || (mixed && !distinct)}
            onClick={() => void send(current ? "edit" : "save")}
          >
            {tr("Opslaan", "Save")}
          </button>
          {current && (
            <button
              type="button"
              onClick={() => {
                if (
                  window.confirm(
                    tr(
                      "Stekker en meetgeschiedenis verwijderen?",
                      "Remove plug and measurement history?",
                    ),
                  )
                )
                  void send("remove");
              }}
            >
              {tr("Verwijderen", "Remove")}
            </button>
          )}
        </>
      )}
      {busy && <p role="status">{tr("Even geduld…", "One moment…")}</p>}
      {error && (
        <p role="alert">
          {error}{" "}
          {step === 0 &&
            (platform === "matter"
              ? tr(
                  "Deel je stekker eerst met Matter Server op de EMS-host.",
                  "First share your plug with Matter Server on the EMS host.",
                )
              : platform === "ha"
                ? tr(
                    "Koppel Home Assistant onder Apparaten.",
                    "Link Home Assistant under Appliances.",
                  )
                : "")}
        </p>
      )}
      {step > 0 && !current && (
        <button
          type="button"
          onClick={() => {
            fail("");
            go(step - 1);
          }}
        >
          ‹ {tr("Terug", "Back")}
        </button>
      )}
    </fieldset>
  );
}
