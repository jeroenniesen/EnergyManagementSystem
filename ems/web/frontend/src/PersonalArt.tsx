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
function read() {
  try {return localStorage.getItem(key) || standard;} catch {return standard;}
}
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
export function ArtEditor({source}:{source:string}) {
  const saved=useArt();
  const [draft,setDraft]=useState<string|null>(null);
  const [message,setMessage]=useState("");
  const value=draft??saved, values=artValues(value);
  function set(index:number,v:number){
    const digits=values?.slice()??[4,0,2,2];
    digits[index]=v; setDraft(digits.join("")); setMessage("");
  }
  function save(){
    try{localStorage.setItem(key,value);window.dispatchEvent(new Event(key));setDraft(null);setMessage(tr("Bewaard op dit apparaat.","Saved on this device."));}
    catch {setMessage(tr("Bewaren is geblokkeerd in deze browser.","This browser blocked saving."))}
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
  return <details className="art-editor" onToggle={e=>{if(!e.currentTarget.open){setDraft(null);setMessage("")}}}>
    <summary>{tr("Uiterlijk aanpassen","Personalise appearance")}</summary>
    <p>{tr("Alleen de afbeelding op dit apparaat verandert. Je energieplan blijft gelijk.","Only the illustration on this device changes. Your energy plan stays the same.")}</p>
    <div className="art-preview">{values?<PersonalHouse value={value}/>:<img src={source} alt=""/>}</div>
    <div>{[tr("Standaard","Original"),tr("Zelf kiezen","Custom")].map((label,i)=>
      <button key={i} type="button" aria-pressed={!!values===!!i} onClick={()=>{setDraft(i?(artValues(saved)?saved:"4022"):standard);setMessage("")}}>{label}</button>)}</div>
    {values&&<>{pick(0,tr("Woning","Home"),homes())}{color(1,tr("Gevel","Walls"))}
      {pick(2,tr("Auto","Car"),cars())}{values[2]!==4&&<>
      <svg className="car-sample" viewBox="91 10 540 252" aria-hidden="true">
        <CarPaint size={values[2]} paint={values[3]}/>
      </svg>
      {color(3,tr("Lak","Paint"))}</>}</>}
    {draft!==null&&<div><button type="button" onClick={save}>{tr("Bewaar uiterlijk","Save appearance")}</button>
      <button type="button" onClick={()=>{setDraft(null);setMessage("")}}>{tr("Annuleer","Cancel")}</button></div>}
    <small role="status">{message}</small>
  </details>
}
