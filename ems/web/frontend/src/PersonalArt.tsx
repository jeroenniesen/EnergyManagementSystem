import { useState, useSyncExternalStore } from "react";
import { tr } from "./i18n";
import "./personalArt.css";

const paints = ["#ecc790","#cc7358","#edf3f2","#85b99c","#71a7d6","#647386"];
const palette = () => [tr("Zand","Sand"),"Terracotta",tr("Wit","White"),tr("Salie","Sage"),tr("Blauw","Blue"),tr("Grafiet","Graphite")];
const homes = () => [tr("Appartement","Apartment"),tr("Rijtjeshuis","Terraced"),tr("Rijtjeshuis (hoek)","End of terrace"),
  tr("Vrijstaand (klein)","Detached (small)"),tr("Vrijstaand (middel)","Detached (medium)"),tr("Vrijstaand (groot)","Detached (large)")];
const cars = () => [tr("Klein","Small"),tr("Middel","Medium"),tr("Groot","Large"),tr("Extra groot","Extra large"),tr("Geen auto","No car")];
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

// A single silhouette for the driveway and the full-size charging scene.
function CarShape({size,paint}:{size:number;paint:string}) {
  const end = [82,94,105,117][size];
  const height = [32,34,40,44][size];
  return <g>
    <ellipse cx={end/2} cy="1" rx={end/2+4} ry="5" fill="#112d38" opacity=".55"/>
    <path d={`M0 -7V-19L8 -${height-4}Q10 -${height} 18 -${height}H${end-42}Q${end-34} -${height} ${end-19} -21L${end-4} -17Q${end} -16 ${end} -7Z`} fill={paint}/>
    <path d={`M10 -21L14 -${height-4}H${end-46}V-21ZM${end-42} -21V-${height-4}L${end-36} -${height-4}L${end-23} -21Z`} fill="#243f55"/>
    <path d={`M1 -19H${end-21}L${end-4} -15`} fill="none" stroke="#fff" opacity=".55"/>
    <path d="M0 -16H7" stroke="#fe886d" strokeWidth="3"/>
    <path d={`M${end-10} -14h9`} stroke="#fff4cc" strokeWidth="3"/>
    {[16,end-17].map(x=><g key={x}><circle cx={x} cy="-8" r="10" fill="#102535"/><circle cx={x} cy="-8" r="5" fill="#acbdce"/></g>)}
  </g>;
}
export function CustomRide({original}:{original:string}) {
  const values=artValues(useArt());
  if(!values || values[2]===4)return <div dangerouslySetInnerHTML={{__html:original}}/>;
  return <svg className="art" viewBox="0 0 640 277" aria-hidden="true">
    <circle cx="488" cy="58" r="32" fill="var(--glow)"/>
    <ellipse cx="320" cy="222" rx="297" ry="25" fill="#315458"/>
    <rect x="64" y="71" width="48" height="152" rx="10" fill="#95aeb8"/>
    <rect x="72" y="83" width="32" height="38" rx="6" fill="#17323b"/>
    <g transform="translate(158,218) scale(3.85)"><CarShape size={values[2]} paint={paints[values[3]]}/></g>
    <g className="cable" fill="none" strokeLinecap="round">
      <path d="M111 99C126 135 73 217 121 221S126 147 158 135" stroke="#58988f" strokeWidth="7"/>
      <path className="moving" d="M111 99C126 135 73 217 121 221S126 147 158 135" stroke="var(--beam)" strokeWidth="4" strokeDasharray="16 69"/>
    </g>
  </svg>;
}
export function PersonalHouse({value,night=false,car=true}:{value:string;night?:boolean;car?:boolean}) {
  const [home,wall,size,body]=artValues(value)??[4,0,4,2];
  const w=[122,66,72,76,108,136][home], h=[99,71,71,54,76,86][home];
  const rows=home===0?4:h>60?2:1, cols=home===0?4:3;
  const x=176-w/2;
  const building=(offset:number)=><g key={offset} transform={`translate(${x+offset*(w+1)},${157-h})`}>
    <path d={`M0 0H${w}L${w+30} -15V${h-15}L${w} ${h}H0Z`} fill={offset?"#91a7ab":paints[wall]}/>
    <path d={`M${w} 0l30 -15v${h}l-30 15Z`} fill="#193953" opacity=".42"/>
    {Array.from({length:rows*cols},(_,i)=><rect key={i} x={6+i%cols*w/cols} y={5+Math.floor(i/cols)*h/rows} width={w/cols-11} height={h/rows-10} fill={night?"#ffd98a":"#33566b"} rx="1"/>)}
    <rect x={w/2-7} y={h-24} width="14" height="24" fill="#233e52"/>
    <path d={`M-3 0L28 -16H${w+33}L${w+3} 0Z`} fill="#537282"/>
    {home!==0&&<>
      <path d={`M-3 0L11 -29H${w+16}L${w+33} -16L${w+3} 0Z`} fill="#244359"/>
      <path d={`M-3 0L11 -29H${w+16}L${w+3} 0Z`} fill="#416279"/>
      <path d={`M11 -5L20 -24H${w-2}L${w-11} -5Z`} fill="#18374e" stroke="#91b8cb"/>
      <path d={`M16 -15H${w-6}M${w/2} -5l9 -19`} stroke="#91b8cb"/>
    </>}
  </g>;
  return <svg className="own-house" viewBox="0 0 400 252" aria-hidden="true">
    <circle cx="117" cy="45" r="18" fill={night?"#bedffb":"#ffcf76"}/>
    <path d="M45 155 204 95 352 150 193 213Z" fill="#18343f"/>
    <path d="M45 149 204 89 352 144 193 207Z" fill={night?"#32515a":"#618d84"}/>
    <path d="M185 167 275 133 336 155 245 189Z" fill="#869e9d"/>
    {(home===1||home===2)&&building(-1)}{building(0)}{home===1&&building(1)}
    <ellipse cx="79" cy="131" rx="12" ry="25" fill="#3c8877"/><ellipse cx="94" cy="144" rx="9" ry="17" fill="#61ad91"/>
    <rect x="115" y="145" width="19" height="29" rx="3" fill="#e1e9e9"/><rect x="119" y="151" width="11" height="4" fill="#139d82"/>
    {car&&size!==4&&<g transform="translate(229 172) scale(.8)"><CarShape size={size} paint={paints[body]}/></g>}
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
      {pick(2,tr("Auto","Car"),cars())}{values[2]!==4&&color(3,tr("Lak","Paint"))}</>}
    {draft!==null&&<div><button type="button" onClick={save}>{tr("Bewaar uiterlijk","Save appearance")}</button>
      <button type="button" onClick={()=>{setDraft(null);setMessage("")}}>{tr("Annuleer","Cancel")}</button></div>}
    <small role="status">{message}</small>
  </details>
}
