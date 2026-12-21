import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./auth";
import { tr } from "./i18n";
import "./TibberVehicle.css";

const redirect = "http://localhost:8080/tibber-return.html";
export type VehicleReading = {
  status: string; linked: boolean; pct?: number; reported_at?: string;
  checked_at?: string; estimated_pct?: number; fresh?: boolean;
};
type Status = VehicleReading & { revision: string; managed: boolean; name?: string };
type Flow = { flow: string; url?: string; cars?: { key: string; name: string }[] };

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
    case "expired": case "wrong_session": return tr("Deze link is verlopen. Start opnieuw.", "This link expired. Start again.");
    case "inactive": return tr("Sla Tibber en laadadvies eerst op.", "Save Tibber and charging advice first.");
    case "invalid_request": return tr("Controleer je client-ID of het volledige terugkeeradres.", "Check your client ID or the full return address.");
    default: return tr("Verbinding mislukt. Probeer opnieuw.", "Connection failed. Try again.");
  }
}

function time(value: string) {
  return new Date(value).toLocaleString(undefined, {day:"numeric", month:"short", hour:"2-digit", minute:"2-digit"});
}

export function TibberReading({value}: {value: VehicleReading}) {
  const current = value.status === "current";
  return <div className="tv-reading">
    <div className="hh-line"><strong>{value.pct != null ? value.pct + "% · " : ""}{current || value.pct == null ? "Tibber" : tr("Laatst bekend", "Last known")}</strong>
      {value.reported_at && <small>{tr("Tibber-contact", "Tibber contact")} · {time(value.reported_at)}</small>}</div>
    {!current && <span>{message(value.status)}</span>}
    {value.estimated_pct != null && <span className="tv-estimate">{tr("Schatting met Peblar", "Peblar estimate")} · {value.estimated_pct}%</span>}
  </div>;
}

export function TibberVehicle({ready}: {ready:boolean}) {
  const [info, setInfo] = useState<Status>();
  const [phase, setPhase] = useState<"home"|"begin"|"allow"|"pick"|"remove">("home");
  const [client,setClient] = useState("");
  const [callback,setCallback] = useState("");
  const [flow,setFlow] = useState<Flow>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const pending = useRef(false);
  const local = location.origin === new URL(redirect).origin;
  async function send(action:string, extra:Record<string,string> = {}, accepted?:()=>void) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true); setError("");
    try {
      const r = await apiFetch("/api/settings/tibber-vehicle", {method:"POST",
        headers:{"Content-Type":"application/json"},
        body: JSON.stringify({action, revision:info?.revision, flow:flow?.flow, ...extra})});
      const data = await r.json();
      if (!r.ok) {
        setError(message(r.status === 403 ? "local_admin" : data.detail));
        if (action === "exchange" && data.detail !== "wrong_session") setPhase("begin");
        if (data.detail === "changed" || data.detail === "expired") { setInfo(undefined); setFlow(undefined); setPhase("home"); }
        return;
      }
      if (action === "begin") { setPhase("allow"); setFlow(data); }
      else if (action === "exchange") { accepted?.(); setFlow(data); setPhase("pick"); }
      else { setInfo(data); setPhase("home"); setFlow(undefined); }
    } catch { setError(message("failed")); }
    finally { setBusy(false); pending.current=false; setCallback(""); }
  }
  useEffect(() => { if (ready) void send("status"); }, [ready]);
  useEffect(() => {
    if (phase !== "allow" || !local || !flow?.url || !("BroadcastChannel" in window)) return;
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
    if (!ready || !info || phase !== "home") return;
    const timer=setInterval(()=>{ if(!document.hidden && !document.querySelector(".tv-panel:focus-within, .tv-panel:hover")) void send("status"); },60000);
    return ()=>clearInterval(timer);
  },[phase,info,ready]);
  if(!ready) return <p className="advisor-hint">{tr("Zet laadadvies aan en sla je keuze op om Tibber te koppelen.", "Enable charging advice and save your selection to connect Tibber.")}</p>;
  const button=(label:string,run:()=>void,primary=false,disabled=false)=><button type="button" className={primary?"hh-primary":"btn-ghost"} disabled={disabled || busy} onClick={run}>{label}</button>;
  return <section className="tv-panel" aria-label="Tibber" aria-busy={busy}>
    {info?.name && <strong>{info.name}</strong>}
    {phase==="home" && info && <>
      <TibberReading value={info}/>
      {info.checked_at && <small>{tr("Laatst gecontroleerd","Last checked")} · {time(info.checked_at)}</small>}
      {info.managed && <small>{tr("Beheerd op de EMS-server","Managed on the EMS server")}</small>}
      <div className="hh-actions">
        {info.linked && button(tr("Controleer verbinding","Check connection"),()=>void send("check"))}
        {!info.managed && button(info.linked?tr("Opnieuw verbinden","Reconnect"):tr("Verbind met Tibber","Connect Tibber"),()=>{setError("");setPhase("begin");},!info.linked)}
        {info.linked && !info.managed && button(tr("Ontkoppel","Disconnect"),()=>setPhase("remove"))}
      </div>
    </>}
    {phase==="begin" && <>
      <strong>{tr("1 · Toegang tot je auto","1 · Access your car")}</strong>
      <span>{tr("EMS leest alleen je auto uit. Tibber blijft het laden regelen.","EMS only reads your car. Tibber keeps scheduling charging.")}</span>
      <details><summary>{tr("Eenmalig een client-ID maken","Create a client ID once")}</summary>
        <p><a target="_blank" rel="noopener noreferrer" href="https://data-api.tibber.com/clients/manage/">{tr("Open Tibber","Open Tibber")} ↗</a> · {tr("Maak een client voor EMS. Kies leestoegang voor gebruiker, woningen en voertuigen en offline toegang. Registreer dit terugkeeradres exact.","Create an EMS client. Allow user, homes, vehicles and offline access. Register this exact redirect URI.")}</p>
        <code>{redirect}</code>
      </details>
      <label>Client ID<input autoComplete="off" spellCheck={false} value={client} onChange={e=>setClient(e.target.value.trim())} placeholder={tr("Alleen de ID, geen geheim","ID only, no secret")}/></label>
      {button(tr("Ga verder","Continue"),()=>void send("begin",{client_id:client}),true,!client)}
    </>}
    {phase==="allow" && <>
      <strong>{tr("2 · Geef toestemming bij Tibber","2 · Allow access in Tibber")}</strong>
      <span>{local?tr("Dit scherm gaat vanzelf verder.","This screen continues automatically."):tr("Op de Mac mini via localhost:8080 gaat dit vanzelf. Op dit apparaat kan de laatste pagina niet laden. Kopieer dan het volledige adres uit de adresbalk en plak het hieronder.","Automatic on the Mac mini at localhost:8080. On this device the final page may not load. Copy the full address from the address bar and paste below.")}</span>
      <a href={flow?.url} target="_blank" rel="noopener noreferrer">{tr("Open Tibber","Open Tibber")} ↗</a>
      <details open={!local || !("BroadcastChannel" in window)}>
        <summary>{tr("Niet automatisch teruggekeerd?", "Didn’t return automatically?")}</summary>
        <small>{tr("Plak het adres alleen hier. Heb je EMS opnieuw geladen? Begin dan opnieuw.", "Paste the address here only. If you reloaded EMS, start again.")}</small>
        <label>{tr("Terugkeeradres van Tibber","Tibber return URL")}<input type="password" autoComplete="off" value={callback} onChange={e=>setCallback(e.target.value.trim())}/></label>
        {button(tr("Auto’s ophalen","Find cars"),()=>void send("exchange",{callback}),true,!callback)}
      </details>
    </>}
    {phase==="pick" && <>
      <strong>{tr("3 · Welke auto wil je koppelen?","3 · Which car should EMS connect?")}</strong>
      {flow?.cars?.map(car=><button type="button" className="hh-primary" key={car.key} disabled={busy} onClick={()=>void send("select",{choice:car.key})}>{car.name} ›</button>)}
    </>}
    {phase==="remove" && <>
      <span>{tr("EMS stopt met uitlezen. Trek voor volledige intrekking ook de toestemming bij Tibber in. Slim laden blijft actief.","EMS stops reading. To revoke access fully, also remove permission in Tibber. Smart charging stays active.")}</span>
      {button(tr("Ontkoppeling bevestigen","Confirm disconnect"),()=>void send("disconnect"))}
    </>}
    {error && <span role="alert">{error}</span>}
    {busy && <span role="status">{tr("Even geduld…","Please wait…")}</span>}
    {!info && !busy && button(tr("Opnieuw proberen","Retry"),()=>void send("status"))}
    {phase!=="home" && button(tr("Annuleren","Cancel"),()=>{
      if(flow) void send("cancel");
      setPhase("home"); setFlow(undefined); setCallback(""); setError("");
    })}
  </section>;
}
