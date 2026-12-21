import { useState } from "react";
import { apiFetch } from "./auth";
import { tr } from "./i18n";
import { Icon } from "./icons";

export type PeblarStatus = {
  source: "environment" | "local" | "demo";
  revision?: number;
  ip?: string | null;
  state?: string | null;
};

function problem(status: number) {
  switch (status) {
    case 412:
      return tr(
        "De API staat op lezen en schrijven. Kies ReadOnly op de Peblar of geef hieronder toestemming voor alleen uitlezen.",
        "The API allows writes. Choose ReadOnly on the Peblar or consent below to monitoring only.",
      );
    case 422:
      return tr(
        "Vul een lokaal IPv4-adres en een token van 64 tekens in.",
        "Enter a local IPv4 address and a 64-character token.",
      );
    case 424:
      return tr(
        "De Peblar meldt een storing. Controleer de laadpaal.",
        "The Peblar reports a fault. Check the charger.",
      );
    case 500:
    case 503:
      return tr(
        "Verbinding met EMS mislukt. Vernieuw Mijn huis.",
        "Could not connect to EMS. Refresh My home.",
      );
    case 504:
      return tr(
        "De Peblar is niet bereikbaar vanaf EMS. Controleer het IP-adres en de lokale REST API.",
        "EMS cannot reach the Peblar. Check the IP address and local REST API.",
      );
    case 502:
      return tr(
        "Uitlezen mislukt. Controleer het token en de REST API van de Peblar.",
        "Could not read the charger. Check the token and Peblar REST API.",
      );
    case 409:
      return tr(
        "De koppeling is elders gewijzigd. Vernieuw Mijn huis.",
        "The connection changed elsewhere. Refresh My home.",
      );
    default:
      return tr(
        "Controleer je lokale beheerderslogin en vernieuw Mijn huis.",
        "Check your local admin login and refresh My home.",
      );
  }
}

export function PeblarSetup({
  config,
  dirty,
  reload,
  wait,
}: {
  config: PeblarStatus;
  dirty: boolean;
  reload: () => void;
  wait: (busy: boolean) => void;
}) {
  const [open, show] = useState(false);
  const [ip, address] = useState(config.ip || "");
  const [token, secret] = useState("");
  const [error, fail] = useState(0);
  const [observe, consent] = useState(false);
  const [pending, working] = useState(false);
  const linked = Boolean(config.ip);
  if (config.source === "demo") return null;
  const external = config.source === "environment";
  const active = ["charging", "unplugged", "connected"].includes(
    config.state || "",
  );
  function reset() {
    fail(0);
    consent(false);
  }
  async function save(remove = false) {
    if (dirty || pending || external) return;
    if (
      remove &&
      !window.confirm(
        tr(
          "Peblar ontkoppelen? EMS stopt met uitlezen. De laadinstellingen blijven gelijk.",
          "Disconnect Peblar? EMS will stop monitoring. Charging settings stay unchanged.",
        ),
      )
    )
      return;
    working(true);
    wait(true);
    try {
      const result = await apiFetch("/api/settings/house/peblar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          remove
            ? { action: "disconnect", revision: config.revision }
            : {
                action: "connect",
                revision: config.revision,
                ip: ip.trim(),
                token: token.trim(),
                observe,
              },
        ),
      });
      if (!result.ok) {
        fail(result.status);
        return;
      }
      secret("");
      reload();
    } catch {
      fail(500);
    } finally {
      working(false);
      wait(false);
    }
  }
  return (
    <div className="hh-peblar">
      <div className="hh-line">
        <strong>Peblar Business</strong>
        {!external && (
          <button
            type="button"
            className="hh-link"
            aria-expanded={open}
            onClick={() => {
              show(!open);
              reset();
              address(config.ip || "");
              secret("");
            }}
          >
            <Icon name="car" />
            {open
              ? tr("Sluiten", "Close")
              : linked
                ? tr("Beheren", "Manage")
                : tr("Laadpaal koppelen", "Connect charger")}
          </button>
        )}
      </div>
      {external && (
        <p className="hh-note">
          {tr("Beheerd via de EMS-server.", "Managed by the EMS server.")}
        </p>
      )}
      {(linked || config.state) && (
        <p className="hh-note" role="status">
          {config.ip && config.ip + " · "}
          {active
            ? tr("Verbonden · alleen uitlezen", "Connected · monitoring only")
            : tr(
                "Geen actuele meting · vernieuw om te controleren",
                "No current reading · refresh to check",
              )}
        </p>
      )}
      {open && (
        <>
          <p className="hh-note">
            {tr(
              "EMS leest via de lokale REST API. Je laadregeling, load balancing en Joulo blijven ongewijzigd.",
              "EMS reads the local REST API. Charging, load balancing and Joulo stay unchanged.",
            )}
          </p>
          <label className="hh-line">
            {tr("Lokaal IP-adres", "Local IP address")}
            <input
              type="text"
              inputMode="decimal"
              autoComplete="off"
              maxLength={15}
              value={ip}
              onChange={(e) => {
                address(e.target.value);
                reset();
              }}
            />
          </label>
          <label className="hh-line">
            {tr("REST API-token", "REST API token")}
            <input
              type="password"
              autoComplete="new-password"
              spellCheck={false}
              value={token}
              onChange={(e) => {
                secret(e.target.value);
                reset();
              }}
            />
          </label>
          <p className="hh-note">
            {tr(
              "Gebruik een vertrouwd thuisnetwerk. De Peblar ontvangt het token via HTTP. Vul bij wijzigen opnieuw het token in.",
              "Use a trusted home network. Peblar receives the token over HTTP. Re-enter it for any change.",
            )}
          </p>
          {error !== 0 && (
            <p className="hh-warning" role="alert">
              {problem(error)}
            </p>
          )}
          {error === 412 && (
            <label>
              <input
                type="checkbox"
                checked={observe}
                onChange={(e) => consent(e.target.checked)}
              />
              {tr(
                "Dit token kan ook schrijven. Ik geef EMS toestemming om het alleen voor uitlezen te gebruiken.",
                "This token can also write. I allow EMS to use it for monitoring only.",
              )}
            </label>
          )}
          {dirty && (
            <p className="hh-note">
              {tr(
                "Bewaar eerst je indeling als concept.",
                "Save your layout as a draft first.",
              )}
            </p>
          )}
          <div className="hh-actions">
            <button
              type="button"
              className="hh-primary"
              disabled={
                dirty ||
                !ip.trim() ||
                !token.trim() ||
                (error === 412 && !observe)
              }
              onClick={() => save()}
            >
              {pending
                ? tr("Even geduld…", "Please wait…")
                : tr("Testen en koppelen", "Test and connect")}
            </button>
            {linked && (
              <button type="button" disabled={dirty} onClick={() => save(true)}>
                {tr("Ontkoppelen", "Disconnect")}
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
