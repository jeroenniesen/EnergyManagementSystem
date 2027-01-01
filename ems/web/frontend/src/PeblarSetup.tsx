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

type Review = {
  proof: string;
  phases: number;
  limit_ma: number;
  power_w: number;
  fuse: string;
  circuit_a: number | null;
  balance: boolean;
  scope: string;
  ev: boolean;
  primary: string;
  conflict: string | null;
};

export function PeblarSetup({
  revision,
  startIP,
  config,
  dirty,
  reload,
  wait,
}: {
  config: PeblarStatus;
  revision: number;
  startIP?: string;
  dirty: boolean;
  reload: () => void;
  wait: (busy: boolean) => void;
}) {
  const [open, show] = useState(
    startIP !== undefined && config.source === "local",
  );
  const [different, reject] = useState(false);
  const [review, preview] = useState<Review>();
  const [balance, setBalance] = useState(false);
  const [ip, address] = useState(startIP || config.ip || "");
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
    reject(false);
    preview(undefined);
    setBalance(false);
    consent(false);
  }
  async function save(remove = false, sameMeter = false) {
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
                action: review ? "pair" : "inspect",
                house_revision: revision,
                ...(review
                  ? { proof: review.proof, same_meter: sameMeter, balance }
                  : {}),
                revision: config.revision,
                ip: ip.trim(),
                token: token.trim(),
                observe,
              },
        ),
      });
      if (!result.ok) {
        preview(undefined);
        setBalance(false);
        fail(result.status);
        return;
      }
      if (!remove && !review) {
        const data = await result.json();
        if (!data.proof) throw Error();
        preview(data);
        fail(0);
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
            <Icon name="bolt" />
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
      {review && (
        <div>
          <p className="hh-note" role="status">
            {tr(
              "Instellingen opgehaald · alleen uitlezen",
              "Settings retrieved · monitoring only",
            )}
          </p>
          <div className="hh-stats">
            <div>
              <b>{review.phases}</b>
              {tr("Fasen", "Phases")}
            </div>
            <div>
              <b>{review.limit_ma / 1000} A</b>
              {tr("Limiet nu", "Limit now")}
            </div>
            <div>
              <b>{review.power_w} W</b>
              {tr("Laden nu", "Charging now")}
            </div>
          </div>
          <h4>{tr("Al bekend in Mijn huis", "Already in My home")}</h4>
          <div className="hh-line">
            {tr("Hoofdaansluiting", "Grid connection")}
            <b>
              {review.fuse === "unset"
                ? "—"
                : review.fuse === "custom"
                  ? tr("Eigen limiet", "Custom")
                  : review.fuse.replace("x", " × ") + " A"}
            </b>
          </div>
          <div className="hh-line">
            {tr("Laadgroep", "Charger circuit")}
            <b>{review.circuit_a ? review.circuit_a + " A" : "—"}</b>
          </div>
          <div className="hh-line">
            Load balancing
            <b>
              {review.balance
                ? review.scope === "grid"
                  ? "P1"
                  : tr("Actief", "Enabled")
                : "—"}
            </b>
          </div>
          <p>
            {tr(
              "EMS vult ontbrekende driefasige aansluitingen in het concept aan. De huidige stroomlimiet zegt niets over de zekering. Tibber en Joulo blijven ongewijzigd.",
              "EMS fills in missing three-phase connections in the draft. The current limit does not identify the fuse. Tibber and Joulo stay unchanged.",
            )}
          </p>
          {review.conflict ? (
            <p role="alert" className="hh-warning">
              {review.conflict === "phase"
                ? tr(
                    "De fasen komen niet overeen. Controleer de aansluiting.",
                    "Phase mismatch. Check the connection.",
                  )
                : tr(
                    "Controleer de indeling. Koppel één laadpaal en verwijder eventuele lege dubbele regels.",
                    "Check the layout. Use one charger and remove empty duplicates.",
                  )}
            </p>
          ) : (
            <>
              {!review.balance && (
                <label>
                  <input
                    type="checkbox"
                    checked={balance}
                    onChange={(e) => setBalance(e.target.checked)}
                  />
                  {tr(
                    "De laadpaal gebruikt de netmeter (P1) voor load balancing",
                    "The charger uses the grid meter (P1) for load balancing",
                  )}
                </label>
              )}
              {review.ev && (
                <p className="hh-note">
                  <b>
                    {tr(
                      "Meet HomeWizard EV deze laadpaal?",
                      "Does HomeWizard EV measure this charger?",
                    )}
                  </b>
                  <br />
                  {review.primary === "ev"
                    ? tr(
                        "Alleen HomeWizard telt mee. Peblar dient als controle.",
                        "Only HomeWizard counts. Peblar is a cross-check.",
                      )
                    : tr(
                        "Alleen Peblar telt mee. HomeWizard dient als controle.",
                        "Only Peblar counts. HomeWizard is a cross-check.",
                      )}
                </p>
              )}
              {different ? (
                <p role="status" className="hh-warning">
                  {tr(
                    "Niet gekoppeld. Controleer de EV-meter in Setup. EMS ondersteunt hier één laadpaal.",
                    "Not linked. Check the EV meter in Setup. EMS supports one charger here.",
                  )}
                </p>
              ) : (
                <>
                  <button
                    type="button"
                    className="hh-primary"
                    disabled={pending || dirty}
                    onClick={() => save(false, review.ev)}
                  >
                    {review.ev
                      ? tr("Ja, koppelen", "Yes, connect")
                      : tr("Koppelen", "Connect")}
                  </button>
                  {review.ev && (
                    <button
                      type="button"
                      className="hh-link"
                      onClick={() => reject(true)}
                    >
                      {tr(
                        "Nee, dit is een andere laadpaal",
                        "No, this is another charger",
                      )}
                    </button>
                  )}
                </>
              )}
            </>
          )}
          <button
            type="button"
            className="hh-link"
            onClick={() => {
              preview(undefined);
              reject(false);
              setBalance(false);
            }}
          >
            {tr("Terug", "Back")}
          </button>
        </div>
      )}
      {open && !review && (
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
                : tr("Instellingen ophalen", "Read settings")}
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
