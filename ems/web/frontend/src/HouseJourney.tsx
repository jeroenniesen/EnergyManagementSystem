import {useState} from "react";
import {apiFetch} from "./auth";
import {tr} from "./i18n";
import type {Snapshot} from "./HouseSettings";
import type {Found} from "./HouseDevices";

type Step="choose"|"find"|"verify"|"review"|"complete";
export type Journey={step:Step;kinds:string[];revision:number};
export function HouseJourney({home,dirty,open,inspect,review,reload}:{
  home:Snapshot;dirty:boolean;inspect:(id:string)=>void;open:(choice?:Found)=>void;review:()=>void;reload:()=>Promise<Journey|null|undefined>
}){
  const [state,set]=useState<Journey>(home.journey??{step:"choose",kinds:["p1"],revision:0});
  const [active,show]=useState(false);
  const [error,warn]=useState("");
  const [found,list]=useState<Found[]>();
  const [busy,wait]=useState(false);
  const [conflict,changed]=useState(false);
  const {step,kinds,revision}=state;
  const labels:Record<string,string>={
    p1:tr("Netmeter","Grid meter")+" · HomeWizard P1",
    kwh:tr("Energiemeter","Energy meter")+" · HomeWizard kWh",
    battery:tr("Thuisaccu","Home battery")+" · Indevolt",
    charger:tr("Laadpaal","Charger")+" · Peblar Business",
  };
  const names=[tr("Wat heb je in huis?","What’s in your home?"),tr("Apparaten verbinden","Connect devices"),
    tr("Controleer de metingen","Check readings"),tr("Klopt je indeling?","Check your layout")];
  const index=["choose","find","verify","review"].indexOf(step);
  async function save(next:Step,close=false){
    wait(true);warn("");
    try{
      const response=await apiFetch("/api/settings/house",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({action:"journey",step:next,kinds,revision})});
      if(!response.ok){
        changed(response.status===409);
        warn(response.status===409?tr("Er is een nieuwere versie. Vernieuw eerst.","Refresh to load newer progress."):
          response.status===424?tr("Nog geen recente live netmeting. Controleer je P1-meter en vernieuw.","No recent live reading. Check your P1 meter and refresh."):
          tr("Niet bewaard. Probeer opnieuw.","Not saved. Try again."));return;
      }
      set(await response.json());show(!close);list(undefined);
    }catch{warn(tr("Verbinding weg. Probeer opnieuw.","Connection lost. Retry."))}
    finally{wait(false)}
  }
  async function refresh(){
    wait(true);warn("");
    try{
      const latest=await reload();
      if(latest&&(conflict||latest.revision>revision)){
        set(latest);list(undefined);changed(false);
      }
    }catch{warn(tr("Vernieuwen mislukt. Probeer opnieuw.","Refresh failed. Retry."))}
    finally{wait(false)}
  }
  async function scan(){
    wait(true);warn("");list(undefined);
    try{
      const r=await apiFetch("/api/setup/discover?house=true",{method:"POST"});
      if(!r.ok)throw Error();
      list((await r.json()).devices.filter((d:Found)=>kinds.includes(d.kind)));
    }catch{warn(tr("Zoeken mislukt. Meld je thuis aan als beheerder of voeg handmatig toe.",
      "Search failed. Sign in at home as admin or add manually."))}
    finally{wait(false)}
  }
  if(!active)return <button type="button" className="hh-link" disabled={dirty}
    onClick={()=>{show(true);if(step==="complete")set({...state,step:"choose"})}}>
    {revision&&step!=="complete"?tr("Installatie hervatten","Resume installation"):tr("Begeleid instellen","Guided setup")} ›</button>;
  if(step==="complete")return <div role="status" className="hh-note">{tr("Je netmeter levert metingen. Bekijk ze op Vandaag bij Wegwijs of Eerste week.","Your grid meter is reporting. Open Guide or First week on Today.")} <button type="button" className="hh-link" onClick={()=>show(false)}>{tr("Sluiten","Close")}</button></div>;
  return <fieldset className="home-journey" disabled={busy||dirty}>
    <div className="hh-line"><small>{tr("Stap","Step")} {index+1}/4</small>
    <button type="button" className="hh-link" onClick={()=>save(step,true)}>{tr("Bewaar voor later","Save for later")}</button></div>
    <progress max={4} value={index+1}/><h3>{names[index]}</h3>
    {step==="choose"&&<>
      <p>{tr("De P1-meter is de basis. Andere apparaten zijn optioneel. Je huidige koppelingen blijven bestaan.",
        "Start with P1. Other devices are optional. Existing links stay in place.")}</p>
      {Object.keys(labels).map(k=><label key={k}><input type="checkbox" checked={kinds.includes(k)} disabled={k==="p1"}
        onChange={e=>set({...state,kinds:e.target.checked?[...kinds,k]:kinds.filter(x=>x!==k)})}/>{labels[k]}</label>)}
      <small>{tr("Ander merk? Sla het over en voeg het later toe in de indeling.","Other brand? Skip it and add it to the layout later.")}</small>
    </>}
    {step==="find"&&<>
      <p>{tr("Zoek op het thuisnetwerk van EMS. Kies daarna per apparaat wat je wilt koppelen. Alleen vinden verandert niets.",
        "Search on the EMS home network. Choose what to connect. Discovery changes nothing.")}</p>
      <button type="button" onClick={scan}>{tr("Zoek apparaten","Find devices")}</button>
      {found&&<><b>{found.length} {tr("gevonden","found")}</b>
      {found.map(d=>d.needs_local_api?<p key={d.ip}>{labels[d.kind]} · {tr("Zet de lokale API aan in HomeWizard en zoek opnieuw.","Enable Local API in HomeWizard and retry.")}</p>:
        <button type="button" className="hh-link" key={d.ip+d.kind} onClick={()=>open(d)}>{labels[d.kind]} · {d.ip} ›</button>)}
      {kinds.filter(k=>!found.some(d=>d.kind===k)).map(k=><small key={k}>{labels[k]} · {tr("Niet gevonden","Not found")}</small>)}</>}
      <button type="button" className="hh-link" onClick={()=>open()}>{tr("Handmatig toevoegen","Add manually")} ›</button>
    </>}
    {step==="verify"&&<>
      <p>{tr("Open een apparaat om de uitgelezen instellingen te controleren. Bevestig de hoofdzekering apart bij je netbeheerder.",
        "Open a device to review its readings. Check the main fuse separately with your grid operator.")}</p>
      {kinds.map(k=>{
        const nodes=home.layout.nodes.filter(n=>n.kind===(k==="p1"?"grid":k==="kwh"?"meter":k));
        if(!nodes.length)return <button type="button" key={k} className="hh-link" onClick={()=>open({kind:k,ip:"",brand:"",model:"",detail:""})}>
          {labels[k]} · {tr("Toevoegen","Add")} ›</button>;
        return nodes.map(n=><button type="button" key={n.id} className="hh-link" onClick={()=>inspect(n.id)}>
          {n.name||home.labels[n.source]||labels[k]} · {home.power[n.source]==null?tr("Geen meting","No reading"):home.power[n.source]+" W"} ›</button>);
      })}
      <small>{tr("Hoofdaansluiting","Grid connection")} · {home.fuse==="unset"?tr("Onbekend","Unknown"):home.fuse}</small>
    </>}
    {(step==="verify"||step==="review")&&<>
      {step==="review"&&<p>{tr("Netmeter","Grid meter")} · {home.power.grid==null||!home.at?tr("Geen meting","No reading"):home.power.grid+" W"}</p>}
      {home.at&&<small>{tr("Gemeten op","Measured at")} {new Date(home.at).toLocaleString()}</small>}
      {!conflict&&<button type="button" className="hh-link" onClick={refresh}>{tr("Metingen vernieuwen","Refresh readings")}</button>}
    </>}
    {step==="review"&&<>
      <p>{tr("Controleer de boom onder deze kaart. Alleen de netmeter telt voor je netverbruik. Afronden activeert geen indeling of bediening.",
        "Review the tree below. Only the grid meter counts toward grid usage. Finishing does not activate a layout or control.")}</p>
      <button type="button" onClick={review}>{tr("Controleer indeling","Check layout")} ›</button>
    </>}
    {kinds.includes("charger")&&<small>{tr("Gebruik je Tibber? Tibber blijft laden. De vermogensbewaking en Joulo blijven ongewijzigd.",
      "Using Tibber? It keeps managing charging. Load balancing and Joulo stay unchanged.")}</small>}
    {busy&&<span role="status">{tr("Even geduld…","Please wait…")}</span>}
    {error&&<p role="alert">{error}</p>}
    {conflict&&<button type="button" onClick={refresh}>{tr("Nieuwere voortgang ophalen","Load newer progress")}</button>}
    <div className="hh-line">
      {index>0&&<button type="button" className="hh-link" onClick={()=>save((["choose","find","verify"] as Step[])[index-1])}>{tr("Terug","Back")}</button>}
      <button className="hh-primary" disabled={conflict} type="button" onClick={()=>save((["find","verify","review","complete"] as Step[])[index])}>
      {step==="review"?tr("Naar mijn eerste week","Start my first week"):tr("Verder","Continue")} ›</button>
    </div>
  </fieldset>
}
