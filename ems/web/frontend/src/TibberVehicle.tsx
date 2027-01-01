import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";
import "./TibberVehicle.css";

const redirect = "http://localhost:8080/tibber-return.html";
export type VehicleReading = {
  status: string; linked: boolean; pct?: number; reported_at?: string;
  checked_at?: string; estimated_pct?: number; fresh?: boolean;
};
type Inventory = {
  fields: { group: string; field: string; shape: string; unit?: string | null }[];
  contact: string; other: number; other_dates: number; missing: string[];
  resolutions: string[] | null; retention_days: number | null;
};

function VehicleFields({ report }: { report: Inventory }) {
  const age: Record<string, string> = {
    recent: "< 5 min", current: "5–15 min", older: "> 15 min",
  };
  return <details>
    <summary>{tr("Wat deelt Tibber?", "What does Tibber share?")}</summary>
    <div className="tv-stack">
      <small>{tr("Laatste controle. Een laadgrens zegt niets over je vertrektijd. EMS gebruikt je eigen rit of weekschema.",
        "Last check. A charge limit does not give a departure time. EMS uses your trip or weekly schedule.")}</small>
      <span>{tr("Contact met de auto", "Vehicle contact")} · {age[report.contact] ?? tr("Onbekend","Unknown")}</span>
      {report.fields.map(f => <code key={f.group + f.field}>{f.field} · {f.shape} {f.unit} ({f.group})</code>)}
      <small>{tr("Overige velden", "Other fields")} · {report.other} ({report.other_dates} {tr("met datumtype","date fields")})</small>
      {!!report.missing.length && <small>{tr("Ontbreekt","Missing")} · {report.missing.join(", ")}</small>}
      <span>{tr("Beschikbare historie", "History support")} · {report.resolutions?.join(", ") ||
        (report.resolutions ? tr("Geen bekende intervallen","No recognized intervals") : tr("Onbekend","Unknown"))}
        {report.retention_days != null && " · " + report.retention_days + tr(" dagen"," days")}</span>
      <small>{tr("Alleen veldinformatie en de ouderdom van het contact. Geen accupercentage of identificatie.",
        "Only field information and contact age. No battery level or identifiers.")}</small>
      <details>
        <summary>{tr("Veldrapport", "Field report")}</summary>
        <textarea readOnly aria-label={tr("Veldrapport", "Field report")} rows={4} onFocus={e => e.currentTarget.select()}
          value={JSON.stringify(report)} />
      </details>
    </div>
  </details>;
}

type Status = VehicleReading & { diagnostics?: Inventory | null; can_submit_secret?: boolean; allow_http_secret?: boolean; resume_error?: string; failed_flow?: string; revision: string; managed: boolean; name?: string; relay_callback?: string; resume_flow?: string; check?: string };
type Flow = { flow: string; relay?: boolean; check?: string; url?: string; cars?: { key: string; name: string }[] };

function message(code: string) {
  switch (code) {
    case "unlinked": return tr("Koppel je auto om het accupercentage automatisch te zien.", "Connect your car to see its battery level automatically.");
    case "changed": return tr("De auto is gewijzigd. Controleer de koppeling.", "The car has changed. Check the connection.");
    case "current": return tr("Verbonden", "Connected");
    case "waiting": return tr("Wachten op Tibber", "Waiting for Tibber");
    case "older": return tr("Nog geen nieuwe stand. Je auto kan slapen. EMS wacht op Tibber voor een nieuw plan.", "No new reading yet. Your car may be asleep. EMS is waiting for Tibber before planning.");
    case "storage": return tr("Controleer de opslag op de EMS-server.", "Check storage on your EMS server.");
    case "authorization": return tr("Controleer je toestemming bij Tibber en verbind opnieuw.", "Check access in Tibber and reconnect.");
    case "limited": case "offline": return tr("Tibber is tijdelijk niet bereikbaar. EMS probeert het opnieuw.", "Tibber is unavailable. EMS will retry.");
    case "invalid": case "no_reading": return tr("Tibber geeft geen bruikbare accustand door. Controleer je auto in Tibber.", "No usable battery level. Check your car in Tibber.");
    case "no_home": case "no_car": return tr("Geen auto gevonden. Controleer je woning en de auto onder Power-ups in Tibber.", "No car found. Check your home and car under Power-ups in Tibber.");
    case "local_admin": return tr("Open EMS thuis als beheerder.", "Open EMS at home as an administrator.");
    case "managed": return tr("Deze koppeling wordt op de EMS-server beheerd.", "This connection is managed on the EMS server.");
    case "busy": return tr("Er loopt al een controle. Probeer het zo opnieuw.", "A check is already running. Try again shortly.");
    case "demo": return tr("Verbinden kan alleen in een live installatie.", "Pairing requires a live installation.");
    case "denied": return tr("Geen toestemming gegeven. Je koppeling blijft ongewijzigd.", "Access declined. Your connection is unchanged.");
    case "invalid_callback": return tr("Dit adres is niet compleet. Kopieer na toestemming de volledige adresbalk met code en state. Het vaste terugkeeradres alleen werkt niet.", "Copy the entire address after approval, including code and state. The registered return URL alone won’t work.");
    case "wrong_session": return tr("Dit adres hoort bij een andere poging. Gebruik het laatste Tibber-tabblad.", "Use the address from the latest Tibber tab. This one belongs to another request.");
    case "discovery_limited": return tr("Tibber krijgt te veel verzoeken. Probeer het over een paar minuten.", "Tibber is receiving too many requests. Try again in a few minutes.");
    case "discovery_invalid": case "discovery_offline": return tr("Tibber kon de autolijst niet laden. Je hoeft niet opnieuw in te loggen.", "Tibber could not load your cars. No need to sign in again.");
    case "permission_missing": return tr("Geef EMS leestoegang tot profiel, e-mail, woningen en voertuigen en sta offline toegang toe.", "Allow read access to profile, email, homes and vehicles and enable offline access.");
    case "client_without_secret": return tr("Tibber weigerde de aanmelding zonder Client Secret. Vul je Client ID en Client Secret samen in.", "Tibber rejected sign-in without a Client Secret. Enter both your Client ID and Client Secret.");
    case "client_rejected": return tr("EMS heeft het Client Secret meegestuurd. Tibber heeft de aanmelding geweigerd. Controleer of beide gegevens uit dezelfde actieve registratie komen.", "EMS sent the Client Secret. Tibber rejected sign-in. Check that both credentials belong to the same active registration.");
    case "client_not_allowed": return tr("Tibber staat deze aanmeldmethode niet toe voor deze client. Controleer de registratie in de Tibber Data API.", "Tibber does not allow this sign-in method for this client. Check the registration in the Tibber Data API.");
    case "client_auth": return tr("Tibber accepteert de aanmeldgegevens van EMS niet. Controleer of de Client ID en het Client Secret bij dezelfde Tibber-client horen.", "Tibber rejected the EMS credentials. Check that the Client ID and Client Secret belong to the same Tibber client.");
    case "invalid_secret": return tr("Controleer het Client Secret. Dit is een andere waarde dan de Client ID.", "Check the Client Secret. It is different from the Client ID.");
    case "confirm_http": return tr("Bevestig de verzending via HTTP voor deze koppeling.", "Confirm sending over HTTP for this connection.");
    case "secure_connection": return tr("Gebruik voor het Client Secret HTTPS of open EMS op de Mac mini zelf via http://localhost:8080.", "To enter a Client Secret, use HTTPS or open EMS on the Mac mini itself at http://localhost:8080.");
    case "invalid_grant": return tr("Tibber heeft de eenmalige toegangscode geweigerd. Controleer het terugkeeradres en geef opnieuw toestemming.", "Tibber rejected the one-time authorization code. Check the redirect URI and approve again.");
    case "consent_failed": return tr("Tibber heeft de aanvraag geweigerd. Controleer de clientgegevens en het terugkeeradres en geef opnieuw toestemming.", "Tibber rejected the request. Check the client credentials and redirect URI, then approve again.");
    case "exchange_limited": return tr("Tibber krijgt te veel verzoeken. Wacht enkele minuten en geef opnieuw toestemming.", "Too many requests to Tibber. Wait a few minutes and approve again.");
    case "exchange_failed": return tr("EMS kon de toestemming niet bevestigen bij Tibber. Probeer het later met nieuwe toestemming.", "EMS could not confirm access with Tibber. Try again later with a new approval.");
    case "poll_failed": return tr("Nog geen verbinding met EMS. We proberen het opnieuw.", "Waiting for a connection to EMS. Retrying automatically.");
    case "relay_limited": return tr("Te veel koppelpogingen. Probeer het over tien minuten opnieuw.", "Too many connection attempts. Try again in ten minutes.");
    case "relay_unavailable": return tr("De relay is niet bereikbaar. Probeer het later of kies de lokale koppeling.", "Relay unavailable. Try later or use the local connection.");
    case "expired": return tr("Deze poging is verlopen. Geef opnieuw toestemming.", "This attempt expired. Approve access again.");
    case "inactive": return tr("Sla Tibber en laadadvies eerst op.", "Save Tibber and charging advice first.");
    case "invalid_request": return tr("Controleer je client-ID of het volledige terugkeeradres.", "Check your client ID or the full return address.");
    default: return tr("Verbinding mislukt. Probeer opnieuw.", "Connection failed. Try again.");
  }
}

function time(value: string, timeZone?: string) {
  return new Date(value).toLocaleString(locale(), {timeZone,day:"numeric", month:"short", hour:"2-digit", minute:"2-digit"});
}

export function TibberReading({value,zone}: {value: VehicleReading; zone?:string}) {
  const current = value.status === "current";
  return <div className="tv-reading">
    <div className="hh-line"><strong>{value.pct != null ? value.pct + "% · " : ""}{current || value.pct == null ? "Tibber" : tr("Laatst bekend", "Last known")}</strong>
      {value.reported_at && <small>{tr("Tibber-contact", "Tibber contact")} · {time(value.reported_at, zone)}</small>}</div>
    {!current && <span>{message(value.status)}</span>}
    {value.estimated_pct != null && <span className="tv-estimate">{tr("Schatting met Peblar", "Peblar estimate")} · {value.estimated_pct}%</span>}
  </div>;
}

export function TibberVehicle({ready}: {ready:boolean}) {
  const [info, setInfo] = useState<Status>();
  const [phase, setPhase] = useState<"home"|"begin"|"guide"|"client"|"allow"|"discover"|"restart"|"pick"|"remove">("home");
  const [installed,setInstalled] = useState(false);
  const [client,setClient] = useState("");
  const [localOnly,setLocalOnly] = useState(false);
  const [copyHint,setCopyHint] = useState("");
  const [polling,setPolling] = useState(false);
  const [opened,setOpened] = useState(false);
  const secret = useRef<HTMLInputElement>(null);
  const [idOnly,setIdOnly] = useState(false);
  const secure = info?.can_submit_secret && window.isSecureContext &&
    (location.protocol === "https:" || ["localhost","127.0.0.1","[::1]"].includes(location.hostname));
  const httpSecret = info?.allow_http_secret === true && location.protocol === "http:";
  const canEnterSecret = secure || httpSecret;
  const relay = !!info?.relay_callback && !localOnly;
  const explainAccess = phase==="client" && !canEnterSecret && !idOnly;
  const [callback,setCallback] = useState("");
  const [flow,setFlow] = useState<Flow>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const pending = useRef(false);
  const cancelAfterPoll = useRef<(() => void) | null>(null);
  const local = location.origin === new URL(redirect).origin;
  async function send(action:string, extra:Record<string,string|boolean> = {}, accepted?:()=>void): Promise<boolean | undefined> {
    if (pending.current) {
      if (action !== "cancel" || !polling || cancelAfterPoll.current) return;
      await new Promise<void>(resolve => { cancelAfterPoll.current = resolve; });
    }
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      const r = await apiFetch("/api/settings/tibber-vehicle", {method:"POST", redirect:"error",
        signal: action==="poll" && typeof AbortSignal.timeout==="function" ? AbortSignal.timeout(8000) : undefined,
        headers:{"Content-Type":"application/json"},
        body: JSON.stringify({action, revision:info?.revision, flow:flow?.flow ?? info?.resume_flow, ...extra})});
      const data = await r.json();
      if (action === "poll" && cancelAfterPoll.current) return;
      if (!r.ok) {
        if (action === "cancel" && ["expired","changed"].includes(data.detail)) {
          setFlow(undefined); setPhase("home"); setCallback(""); setInfo(undefined);
          pending.current = false;
          return await send("status");
        }
        setError(message(r.status === 403 ? "local_admin" : data.detail));
        if (action==="poll" && data.detail==="busy") { setError(""); return; }
        if (action === "poll" && data.detail !== "busy") setPolling(false);
        if (["no_car","no_home"].includes(data.detail) || data.detail?.startsWith?.("discovery_")) {
          accepted?.();
          setCallback("");
          setPhase("discover");
        } else if (["denied","expired","changed","permission_missing","client_auth","client_without_secret","client_rejected","client_not_allowed","invalid_grant","consent_failed","exchange_limited","exchange_failed"].includes(data.detail)) {
          setCallback("");
          setPhase("restart");
        }
        return;
      }
      if (data.waiting) {
        if (!flow) { setFlow(data); setPhase("allow"); setPolling(true); setOpened(true); }
        return;
      }
      setPolling(false);
      setCallback("");
      if (action === "begin") {
        const url = new URL(data.url);
        const expected = relay ? "https://relay.smart-energy-manager.com/v1/tibber/start" : "https://thewall.tibber.com/connect/authorize";
        if (url.origin+url.pathname !== expected || url.username || url.password ||
            !!data.relay !== relay || (relay && !/^[0-9]{6}$/.test(data.check))) throw Error();
        setPhase("allow"); setFlow(data); setOpened(false); setPolling(!!data.relay);
      }
      else if (data.cars) { accepted?.(); setFlow(data); setPhase("pick"); }
      else {
        if (action!=="status") setInstalled(action==="select");
        setInfo(data); setPhase(data.resume_error ? "restart" : "home");
        setFlow(data.failed_flow ? {flow:data.failed_flow} : undefined);
        if (data.resume_error) setError(message(data.resume_error));
      }
      return true;
    } catch {
      if (action==="poll" && polling && !cancelAfterPoll.current) setError(message("poll_failed"));
      else { setPolling(false); setError(message("failed")); }
    } finally {
      setBusy(false);
      pending.current=false;
      cancelAfterPoll.current?.();
      cancelAfterPoll.current=null;
    }
  }
  useEffect(() => { if (ready) void send("status"); }, [ready]);
  useEffect(() => {
    if (!ready || phase!=="home" || !info?.resume_flow) return;
    if (!info.check) void send("discover");
    else setPolling(true);
  },[phase,info,ready]);
  useEffect(() => {
    if (!ready || !polling || !(phase==="allow" && flow?.relay || phase==="home" && info?.check)) return;
    const poll=()=>{ if (!document.hidden) void send("poll"); };
    const timer=setInterval(poll,3000);
    document.addEventListener("visibilitychange",poll);
    window.addEventListener("focus",poll);
    window.addEventListener("pageshow",poll);
    return ()=>{
      clearInterval(timer);
      document.removeEventListener("visibilitychange",poll);
      window.removeEventListener("focus",poll);
      window.removeEventListener("pageshow",poll);
    };
  },[phase,flow,info,polling,ready]);
  useEffect(() => {
    if (phase !== "allow" || flow?.relay || !local || !flow?.url || !("BroadcastChannel" in window)) return;
    const channel = new BroadcastChannel("ems-tibber-vehicle");
    const state = new URL(flow.url).searchParams.get("state");
    channel.onmessage = ({data}) => {
      if (typeof data !== "string" || !data.startsWith(redirect+"?") || new URL(data).searchParams.get("state") !== state) return;
      void send("exchange", {callback:data}, () => {
        if (channel.onmessage) channel.postMessage({received:state});
      });
    };
    return () => { channel.onmessage = null; channel.close(); };
  },[phase,flow,local]);
  useEffect(() => {
    if (!ready || !info || info.resume_flow || phase !== "home") return;
    const timer=setInterval(()=>{ if(!document.hidden && !document.querySelector(".tv-panel:focus-within, .tv-panel:hover")) void send("status"); },60000);
    return ()=>clearInterval(timer);
  },[phase,info,ready]);
  async function review() {
    setIdOnly(false);
    setPolling(false);
    if (await send(flow || info?.resume_flow ? "cancel" : "status")) setPhase(client?"client":"begin");
  }
  if(!ready) return <p className="advisor-hint">{tr("Zet laadadvies aan en sla je keuze op om Tibber te koppelen.", "Enable charging advice and save your selection to connect Tibber.")}</p>;
  const button=(label:string,run:()=>void,primary=false,disabled=false)=><button type="button" className={primary?"tv-primary":"btn-ghost"} disabled={disabled || (busy && !polling)} onClick={run}>{label}</button>;
  const address=relay && info?.relay_callback ? info.relay_callback : redirect;
  const start=()=>{setIdOnly(false);setInstalled(false);setError("");setCopyHint("");setPhase("begin");};
  const move=(next:"guide"|"client"|"begin")=>{setIdOnly(false);setPhase(next);setError("");};
  const alert=error && <span role="alert">{error}</span>;
  const resume=info?.resume_flow;
  return <section className="tv-panel" aria-label="Tibber" aria-busy={busy && !polling}>
    {phase==="home" && info && <>
      {info.linked && (installed || info.status==="current") &&
        <span className="tv-step" role="status">✓ {tr("Verbonden met Tibber","Connected to Tibber")}</span>}
      {info.name && <strong className="tv-title">{info.name}</strong>}
      {!info.linked && !resume && <strong className="tv-title">{tr("Je accustand via Tibber","Battery level via Tibber")}</strong>}
      {(info.linked || !resume) && <TibberReading value={info}/>}
      {info.linked && info.pct!=null && <progress aria-label={tr("Accustand","Battery level")} value={info.pct} max="100"/>}
      {info.checked_at && <small>{tr("Laatst gecontroleerd","Last checked")} · {time(info.checked_at)}</small>}
      {info.managed && <small>{tr("Beheerd op de EMS-server","Managed on the EMS server")}</small>}
      {alert}
      {resume ? <>
        <strong>{info.check ? tr("Je koppeling is nog bezig","Pairing in progress") : tr("Toestemming ontvangen","Access granted")}</strong>
        {info.check && <>
          <span>{tr("Controlecode","Verification code")} · {info.check}</span>
          <span>{tr("Geef toestemming in het eerder geopende tabblad. Is dat al gesloten zonder toestemming? Annuleer deze poging en begin opnieuw.","Approve in the original tab. If you closed it before approval, cancel this attempt and start again.")}</span>
        </>}
        {button(tr("Verder met koppelen","Resume pairing"),()=>void send(info.check?"poll":"discover"),true)}
        {button(tr("Poging annuleren","Cancel attempt"),()=>void send("cancel"))}
      </> : !info.linked ? !info.managed && <>
        <small>{tr("Tibber blijft het laden regelen.","Tibber still schedules charging.")}</small>
        {button(tr("Verbind met Tibber","Connect Tibber"),start,true)}
      </> : <>
        {installed && <>
          <span>{tr("EMS werkt je accustand automatisch bij. Tibber blijft het laden regelen.","EMS updates the battery level automatically. Tibber still schedules charging.")}</span>
          <a className="tv-primary" href="#car">{tr("Bekijk mijn auto","View my car")} ›</a>
        </>}
        {info.diagnostics && <VehicleFields report={info.diagnostics}/>}
        <details open={["authorization","changed","invalid","storage","offline","limited"].includes(info.status)}>
          <summary>{tr("Verbinding beheren","Manage connection")}</summary>
          <div className="tv-stack">
            {button(tr("Controleer verbinding","Check connection"),()=>void send("check"))}
            {!info.managed && button(tr("Opnieuw verbinden","Reconnect"),start)}
            {!info.managed && button(tr("Ontkoppel","Disconnect"),()=>{setError("");setPhase("remove");})}
          </div>
        </details>
      </>}
    </>}
    {["begin","guide","client"].includes(phase) && <>
      <span className="tv-step">{tr("1 van 3 · Eenmalig instellen","1 of 3 · One-time setup")}</span>
      {phase==="begin" ? <>
        <strong className="tv-title">{tr("Heb je al een client-ID voor EMS?", "Already have a client ID for EMS?")}</strong>
        <span>{tr("Tibber geeft je deze code wanneer je EMS aanmeldt. EMS leest de accustand. Tibber blijft het laden regelen.", "Tibber provides this ID when you register EMS. EMS reads the battery level. Tibber still schedules charging.")}</span>
        {button(tr("Help me aan een client-ID","Help me get a client ID"),()=>move("guide"),true)}
        {button(tr("Ik heb al een client-ID","I already have a client ID"),()=>move("client"))}
      </> : explainAccess ? <>
        <strong className="tv-title">{tr("Koppel je auto op de Mac mini","Connect your car on the Mac mini")}</strong>
        <span>{tr("Via deze verbinding kun je het Client Secret niet veilig invoeren. Open EMS via HTTPS of open dit adres in de browser op de Mac mini zelf.","You can’t enter a Client Secret securely over this connection. Use HTTPS or open this address in a browser on the Mac mini itself.")}</span>
        <code>http://localhost:8080/#manage/settings/ev</code>
        <span>{tr("Log in als beheerder en vul daar de Client ID én het Client Secret in. Laat het terugkeeradres bij Tibber ongewijzigd.","Sign in as an administrator and enter both the Client ID and Client Secret there. Keep the redirect URI in Tibber unchanged.")}</span>
        {button(tr("Mijn client werkt zonder geheim","My client works without a secret"),()=>setIdOnly(true))}
        {button(tr("Terug","Back"),()=>move("begin"))}
      </> : <>
        <strong className="tv-title">{phase==="guide" ? tr("Meld EMS aan bij Tibber","Register EMS with Tibber") : tr("Controleer je Tibber-client","Check your Tibber client")}</strong>
        <span>{phase==="guide" ? tr("Maak een client met de naam EMS. Gebruik dit exacte terugkeeradres.","Create a client named EMS. Use this exact redirect URI.") : tr("Het terugkeeradres in Tibber moet precies overeenkomen met dit adres.","The redirect URI in Tibber must match this address exactly.")}</span>
        <code>{address}</code>
        {button(tr("Kopieer adres","Copy address"),async()=>{
          try {
            await navigator.clipboard.writeText(address);
            setCopyHint(tr("Gekopieerd","Copied"));
          } catch { setCopyHint(tr("Selecteer het adres hierboven om het te kopiëren.","Select the address above to copy it.")); }
        })}
        {copyHint && <small role="status">{copyHint}</small>}
        <span>{tr("Sta leestoegang toe voor je account, profiel, e-mail, woningen en voertuigen. Met offline toegang kan EMS de accustand ook later bijwerken.", "Allow read access to your account, profile, email, homes and vehicles. Offline access lets EMS update the battery level later.")}</span>
        <a target="_blank" rel="noopener noreferrer" href="https://data-api.tibber.com/clients/manage/">{tr("Beheer clients bij Tibber","Manage clients in Tibber")} ↗</a>
        {phase==="guide" ? button(tr("Ik heb mijn client-ID","I have my client ID"),()=>move("client"),true) : <>
          <label>Client ID<input autoComplete="off" spellCheck={false} value={client} onChange={e=>setClient(e.target.value.trim())} placeholder={tr("Alleen de ID, geen geheim","ID only, no secret")}/></label>
          {canEnterSecret && !idOnly && <>
            {httpSecret && <div className="tv-http-warning" id="tv-http-warning" role="note">
              <strong>{tr("Onversleutelde verbinding (HTTP)", "Unencrypted connection (HTTP)")}</strong>
              <span>{tr("Wie het netwerkverkeer kan onderscheppen, kan je Client Secret lezen. Ga alleen verder op je vertrouwde thuisnetwerk. Gebruik bij voorkeur HTTPS of open EMS op de Mac mini zelf via localhost.", "Anyone who can intercept network traffic can read your Client Secret. Continue only on your trusted home network. Prefer HTTPS or open EMS on the Mac mini itself via localhost.")}</span>
            </div>}
            <label>Client Secret<input type="password" ref={secret} aria-describedby={httpSecret?"tv-http-warning":undefined} autoComplete="new-password" spellCheck={false} maxLength={1024}/></label>
            <small>{tr("Na het koppelen bewaart EMS het geheim versleuteld op je Mac mini. De relay ontvangt het niet.", "After pairing, EMS stores the secret encrypted on your Mac mini. It never goes to the relay.")}</small>
          </>}
          <label className="tv-route"><input type="checkbox" checked={idOnly} onChange={e=>{setIdOnly(e.target.checked);setError("");}}/>
            {tr("Mijn client werkt zonder geheim","My client works without a secret")}</label>
          {alert}
          {button(httpSecret && !idOnly ? tr("Toch via HTTP versturen","Send over HTTP anyway") : tr("Ga verder","Continue"),()=>{
            const value=secret.current?.value.trim();
            if (!idOnly && (!canEnterSecret || !value)) {
              setError(tr("Vul het Client Secret in dat Tibber bij deze Client ID heeft gegeven.","Enter the Client Secret Tibber provided with this Client ID."));
              secret.current?.focus();
              return;
            }
            if (value && value===client) { setError(message("invalid_secret")); return; }
            if (secret.current) secret.current.value="";
            void send("begin",{
              client_id:client, via:relay?"relay":"local",
              ...(!idOnly && value ? {client_secret:value} : {}),
              ...(httpSecret && !idOnly && value ? {confirm_http:true} : {})
            });
          },true,!client)}
        </>}
        {button(tr("Terug","Back"),()=>move("begin"))}
      </>}
      {info?.relay_callback && !explainAccess && <details>
        <summary>{tr("Andere koppelmethode","Other connection method")}</summary>
        <label className="tv-route"><input type="checkbox" checked={localOnly} onChange={e=>{setLocalOnly(e.target.checked);setError("");setCopyHint("");}}/>
          {tr("Mijn Tibber-client gebruikt localhost", "My Tibber client uses localhost")}</label>
      </details>}
    </>}
    {phase==="allow" && <>
      <span className="tv-step">{tr("2 van 3 · Toestemming","2 of 3 · Approval")}</span>
      {flow?.relay ? <>
        <strong className="tv-pin">{tr("Controlecode","Verification code")} · {flow.check}</strong>
        {opened ? <span role="status">{tr("Wachten op Tibber… Kom na toestemming terug naar dit tabblad. EMS zoekt je auto vanzelf.","Waiting for Tibber… Return to this tab after approval. EMS will find your car automatically.")}</span> :
          <span>{tr("Ga alleen verder als je op het volgende scherm dezelfde zes cijfers ziet. Geef daarna bij Tibber toestemming en kom terug naar dit tabblad.","Continue only if the next screen shows the same six digits. Then approve access in Tibber and return to this tab.")}</span>}
        {alert}
        {!opened && flow.url && <a className="tv-primary" href={flow.url} target="_blank" rel="noopener noreferrer" onClick={()=>setOpened(true)} onAuxClick={()=>setOpened(true)}>{tr("Controleer de code","Check the code")} ↗</a>}
        {button(tr("Al toestemming gegeven? Zoek mijn auto","Already approved? Find my car"),()=>{setPolling(true);void send("poll");},opened)}
        {button(tr("Opnieuw starten of methode wijzigen","Restart or change method"),review)}
      </> : <>
        <span>{local?tr("Dit scherm gaat vanzelf verder.","This screen continues automatically."):tr("Na toestemming kan het laatste scherm op dit apparaat niet laden. Kopieer dan het volledige adres uit de adresbalk en plak het alleen hieronder.","If the last page does not load on this device after approval, copy the full address from the address bar and paste it here only.")}</span>
        <a href={flow?.url} className="tv-primary" target="_blank" rel="noopener noreferrer">{tr("Geef toestemming bij Tibber","Approve in Tibber")} ↗</a>
        {alert}
        <details open={!local || !("BroadcastChannel" in window) || !!error}>
          <summary>{tr("Niet automatisch teruggekeerd?", "Didn’t return automatically?")}</summary>
          <label>{tr("Terugkeeradres van Tibber","Tibber return URL")}<input type="password" autoComplete="off" value={callback} onChange={e=>setCallback(e.target.value.trim())}/></label>
          {button(tr("Auto’s ophalen","Find cars"),()=>void send("exchange",{callback}),true,!callback)}
        </details>
      </>}
    </>}
    {phase==="discover" && <>
      <strong className="tv-step">{tr("Toestemming ontvangen", "Access granted")}</strong>
      {alert}
      {button(tr("Opnieuw zoeken","Find cars again"),()=>void send("discover"),true)}
      {button(tr("Ander account gebruiken","Use another account"),review)}
    </>}
    {phase==="restart" && <>
      <strong>{tr("Koppeling controleren","Check connection")}</strong>
      {alert}
      {button(tr("Controleer instellingen","Review settings"),review,true)}
    </>}
    {phase==="pick" && <>
      <span className="tv-step">{tr("3 van 3 · Auto kiezen","3 of 3 · Select car")}</span>
      {alert}
      {flow?.cars?.length===1 ? <>
        <strong className="tv-title">{tr("Is dit jouw auto?","Is this your car?")}</strong>
        <strong>{flow.cars[0].name}</strong>
        <span>{tr("Na je bevestiging controleert EMS de eerste accustand.","EMS will check the first battery reading after you confirm.")}</span>
        {button(tr("Ja, koppel deze auto","Yes, connect this car"),()=>void send("select",{choice:flow.cars![0].key}),true)}
      </> : flow?.cars?.map(car=><button type="button" className="tv-primary" key={car.key} disabled={busy} onClick={()=>void send("select",{choice:car.key})}>{car.name} ›</button>)}
      {button(tr("Ander account gebruiken","Use another account"),review)}
    </>}
    {phase==="remove" && <>
      <span>{tr("EMS stopt met uitlezen. Trek voor volledige intrekking ook de toestemming bij Tibber in. Slim laden blijft actief.","EMS stops reading. To revoke access fully, also remove permission in Tibber. Smart charging stays active.")}</span>
      {alert}
      {button(tr("Ontkoppeling bevestigen","Confirm disconnect"),()=>void send("disconnect"))}
    </>}
    {busy && !polling && <span role="status">{phase==="pick" ? tr("Eerste accustand controleren…","Checking first reading…") : phase==="discover" || phase==="allow" ? tr("Auto’s ophalen…","Finding cars…") : tr("Even geduld…","Please wait…")}</span>}
    {!info && !busy && <>{alert}{button(tr("Opnieuw proberen","Retry"),()=>void send("status"))}</>}
    {phase!=="home" && button(tr("Annuleren","Cancel"),()=>{
      setPolling(false);
      if(flow || resume) void send("cancel");
      else { setPhase("home"); setCallback(""); setError(""); }
    })}
  </section>;
}
