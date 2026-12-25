import { apiFetch } from "./auth";
import { useId, useState, useSyncExternalStore } from "react";
import { tr } from "./i18n";
import "./personalArt.css";

const paints = ["#ecc790","#cc7358","#edf3f2","#85b99c","#71a7d6","#647386"];
const palette = () => [tr("Zand","Sand"),"Terracotta",tr("Wit","White"),tr("Salie","Sage"),tr("Blauw","Blue"),tr("Grafiet","Graphite")];
const homes = () => [tr("Appartement","Apartment"),tr("Rijtjeshuis","Terraced"),tr("Rijtjeshuis (hoek)","End of terrace"),
  tr("Vrijstaand (klein)","Detached (small)"),tr("Vrijstaand (middel)","Detached (medium)"),tr("Vrijstaand (groot)","Detached (large)")];
const cars = () => [tr("Klein · Hatchback","Small · Hatchback"),tr("Middel · Fastback","Medium · Fastback"),
  tr("Groot · Crossover","Large · Crossover"),tr("Extra groot · SUV","Extra large · SUV"),tr("Geen auto","No car")];
const key = "ems.art.v1";
const standard = "standard";
const listen = (update:()=>void) => {
  window.addEventListener("storage",update);
  window.addEventListener(key,update);
  return ()=>{window.removeEventListener("storage",update); window.removeEventListener(key,update)};
};
export type Appearance={code:string;revision:number};
let shared:Appearance|null=null;
export function receiveArt(next?:Appearance|null,authoritative=false){
  if(authoritative && !next){shared=null;window.dispatchEvent(new Event(key));return;}
  if(next && (next.code==="standard" || artValues(next.code)) && (authoritative||next.revision>(shared?.revision??0))){
    shared=next;
    window.dispatchEvent(new Event(key));
  }
}
function local() {
  try {return localStorage.getItem(key) || standard;} catch {return standard;}
}
function read(){return shared?.code??local()}
export function useArt(){return useSyncExternalStore(listen,read,()=>standard)}
export function artValues(value:string){
  return /^[0-5][0-5][0-4][0-5]$/.test(value) ? value.split("").map(Number) : null;
}

// Split the bundled scene at the vehicle only. The original charger, moving
// cable and sky retain their own state, including in the installation dialog.
export function CustomRide({original}:{original:string}) {
  const values=artValues(useArt());
  const start=original.search(/<g id="(?:ic-)?evcar">/);
  const cable=original.indexOf('<g class="cable">');
  if(!values || values[2]===4 || start<0 || cable<start)
    return <div dangerouslySetInnerHTML={{__html:original}}/>;
  return <svg className="art" viewBox="0 0 640 277" fill="none" aria-hidden="true">
    <g dangerouslySetInnerHTML={{__html:original.slice(original.indexOf(">")+1,start)}}/>
    <g className="personal-car"><CarPaint size={values[2]} paint={values[3]}/></g>
    <g dangerouslySetInnerHTML={{__html:original.slice(cable,original.lastIndexOf("</svg>"))}}/>
  </svg>;
}

function CarPaint({size,paint}:{size:number;paint:number}) {
  return <PaintedLayer image={`auto-${size}`} mask={`paint-${size}`} tint={paints[paint]} width={640} height={277}/>;
}

// The same pre-rendered architecture and paint masks ship in the iOS bundle.
// Vite only fetches the four URLs used by the selected house and driveway.
const layers=import.meta.glob<string>("./assets/home/*-*.webp", {eager:true,query:"?url&no-inline",import:"default"});
const layer=(name:string)=>layers[`./assets/home/${name}.webp`];

function PaintedLayer({image,mask,tint,width=400,height=252}:{image:string;mask:string;tint:string;width?:number;height?:number}) {
  const id=useId();
  return <g style={{isolation:"isolate"}}>
    <mask id={id} style={{maskType:"alpha"}} maskUnits="userSpaceOnUse" x="0" y="0" width={width} height={height}>
      <image href={layer(mask)} width={width} height={height}/>
    </mask>
    <image href={layer(image)} width={width} height={height}/>
    <rect width={width} height={height} fill={tint} mask={`url(#${id})`} style={{mixBlendMode:"multiply"}}/>
  </g>;
}

export function PersonalHouse({value,phase="day",car=true,clouds=0}:{
  value:string;phase?:"day"|"dawn"|"dusk"|"night";car?:boolean;clouds?:number
}) {
  const [home,wall,size,body]=artValues(value)??[4,0,4,2];
  const light=phase==="dawn"?"dusk":phase;
  return <svg className="own-house" viewBox="0 0 400 252" aria-hidden="true"
    style={clouds ? {filter:`saturate(${1-clouds*.38}) brightness(${1-clouds*.12})`}:undefined}>
    <PaintedLayer image={`house-${home}-${light}`} mask={`walls-${home}`} tint={paints[wall]}/>
    {car&&size!==4&&<g transform="translate(266 143) rotate(-10) scale(-.165 .165) translate(-320 -138.5)"><CarPaint size={size} paint={body}/></g>}
  </svg>;
}
export function SharedHouse({fallback,night=false}:{fallback:string;night?:boolean}){
  const value=useArt();
  return artValues(value)?<PersonalHouse value={value} phase={night?"night":"day"}/>:<img alt="" src={fallback}/>;
}
export function ArtEditor({source,editable}:{source:string;editable:boolean}) {
  const saved=useArt();
  const [draft,setDraft]=useState<string|null>(null);
  const [message,setMessage]=useState("");
  const revision=useSyncExternalStore(listen,()=>shared?.revision??0,()=>0);
  const [base,setBase]=useState<number|null>(null);
  const [busy,wait]=useState(false);
  const [ignored,ignore]=useState(false);
  const original=local();
  const conflict=draft!==null&&base!==revision;
  const alternative=conflict?draft:(!ignored&&draft===null&&artValues(original)&&original!==saved?original:null);
  function edit(code:string|null){setDraft(code);setBase(code===null?null:base??revision);}
  const value=draft??saved, values=artValues(value);
  function set(index:number,v:number){
    const digits=values?.slice()??[4,0,2,2];
    digits[index]=v; edit(digits.join("")); setMessage("");
  }
  async function save(){
    if(!editable||busy||conflict||base===null)return;
    wait(true);setMessage("");
    try{
      const response=await apiFetch("/api/settings/house",{method:"POST",
        headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"appearance",code:value,revision:base})});
      if(response.status===409){
        const latest=await apiFetch("/api/settings/house");
        if(!latest.ok)throw Error();
        receiveArt((await latest.json()).appearance,true);
        return;
      }
      if(response.status===403){setMessage(tr("Meld je thuis aan als beheerder.","Sign in at home as admin."));return;}
      if(!response.ok)throw Error();
      receiveArt(await response.json());
      try{localStorage.removeItem(key)}catch{/* The shared copy is authoritative. */}
      edit(null);setMessage(tr("Bewaard voor je huishouden.","Saved for your household."));
    }catch{setMessage(tr("Niet bewaard. Controleer je verbinding en probeer opnieuw.","Not saved. Check your connection and retry."))}
    finally{wait(false)}
  }
  function preview(code:string){
    return <div className="art-preview">{artValues(code)?<PersonalHouse value={code}/>:<img src={source} alt=""/>}</div>
  }
  function pick(index:number,label:string,names:string[]){
    return <label>{label}<select value={values?.[index]} onChange={e=>set(index,+e.target.value)}>
      {names.map((name,i)=><option value={i} key={i}>{name}</option>)}</select></label>
  }
  function color(index:number,label:string){
    return <fieldset><legend>{label} · {palette()[values![index]]}</legend>
      <div>{paints.map((paint,i)=><button type="button" key={paint} aria-label={label+" "+palette()[i]}
        aria-pressed={i===values![index]} onClick={()=>set(index,i)}><span style={{background:paint}}/></button>)}</div></fieldset>
  }
  return <details className="art-editor" onToggle={e=>{if(!e.currentTarget.open){edit(null);setMessage("")}}}>
    <summary>{tr("Uiterlijk aanpassen","Personalise appearance")}</summary>
    <p>{tr("Iedereen in huis ziet dezelfde afbeelding. Je energieplan blijft gelijk.","Everyone at home sees the same illustration. Your energy plan stays the same.")}</p>
    {!editable?preview(saved):alternative!==null?<section>
      <b>{conflict?tr("Een huisgenoot heeft het uiterlijk gewijzigd.","Someone changed the appearance."):tr("Gedeeld huis","Shared home")}</b>
      {preview(saved)}
      <b>{conflict?tr("Jouw ontwerp","Your design"):tr("Op dit apparaat","On this device")}</b>
      {preview(alternative)}
      <button type="button" onClick={()=>{ignore(true);edit(null);try{localStorage.removeItem(key)}catch{}}}>{tr("Houd het gedeelde huis","Keep shared home")}</button>
      <button type="button" onClick={()=>{setBase(revision);setDraft(alternative)}}>{tr("Bekijk voor je deelt","Preview before sharing")}</button>
    </section>:<fieldset disabled={busy}>
    {preview(value)}
    {!revision&&draft===null&&artValues(original)&&<button type="button" onClick={()=>edit(original)}>{tr("Dit uiterlijk delen","Share this appearance")}</button>}
    <div>{[tr("Standaard","Original"),tr("Zelf kiezen","Custom")].map((label,i)=>
      <button key={i} type="button" aria-pressed={!!values===!!i} onClick={()=>{edit(i?(artValues(saved)?saved:"4022"):standard);setMessage("")}}>{label}</button>)}</div>
    {values&&<>{pick(0,tr("Woning","Home"),homes())}{color(1,tr("Gevel","Walls"))}
      {pick(2,tr("Auto","Car"),cars())}{values[2]!==4&&<>
      <svg className="car-sample" viewBox="91 10 540 252" aria-hidden="true">
        <CarPaint size={values[2]} paint={values[3]}/>
      </svg>
      {color(3,tr("Lak","Paint"))}</>}</>}
    {draft!==null&&<div><button type="button" onClick={save}>{tr("Bewaar uiterlijk","Save appearance")}</button>
      <button type="button" onClick={()=>{edit(null);setMessage("")}}>{tr("Annuleer","Cancel")}</button></div>}
    </fieldset>}
    <small role="status">{message}</small>
  </details>
}
