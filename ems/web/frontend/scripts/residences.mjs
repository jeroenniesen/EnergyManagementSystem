// Architectural elevations in the dashboard's 400 × 252 grid. Render both
// clients' assets with node scripts/render-house.mjs --personal from frontend.
const repeat = (n, draw) => Array.from({length:n}, (_, i) => draw(i)).join("");
const group = (transform, children) => `<g transform="${transform}">${children}</g>`;
const move = (x, y, body) => group(`translate(${x} ${y})`,body);
const rect = (x, y, w, h, fill, extra = "") => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" ${extra}/>`;
const path = (d, fill, extra = "") => `<path d="${d}" fill="${fill}" ${extra}/>`;
const line = (d, color, width, opacity = 1) => path(d,"none",`stroke="${color}" stroke-width="${width}" opacity="${opacity}"`);
const paint = 'class="paint"';
const slate = "#263f4c";
const cream = "#e9eeeb";

function panes(x,y,w,h,n,unlit = false) {
  return move(x,y,
    rect(-1,-1,w+2,h+2,"#183342") +
    rect(0,0,w,h,unlit ? "#355569" : "url(#e78glass)") +
    path(`M0 0H${w*.65}L${w*.23} ${h}H0Z`,"#fff",'opacity=".13"') +
    rect(0,0,w,2,"#132a35",'opacity=".23"') +
    repeat(n-1,i=>rect((i+1)*w/n-.7,0,1.4,h,slate)) +
    rect(-2,h+1,w+4,1.35,cream));
}

function wood(x,y,w,h) {
  return rect(x,y,w,h,"#9f6949") + repeat(Math.floor(w/3),i=>rect(x+3*i,y,2,h,"#d89d6a"));
}

function door(x,y,h) {
  return move(x,y,wood(-3,0,19,h)+rect(0,1,13,h-1,slate)+rect(2,3,9,7,"url(#e78glass)")+
    rect(10,h-10,1,5,"#f1cb85")+rect(-4,-1,21,2.4,"#324b56"));
}

function panels(x,y,w,h,cols,rows) {
  const pw=w/cols, ph=h/rows;
  return move(x,y,rect(-1,0,w+2,h+1,"#122a39")+
    repeat(rows*cols,i=>move(i%cols*pw,Math.floor(i/cols)*ph,
      rect(0,0,pw,ph,"url(#e78pv)",'stroke="#c7dce5" stroke-width=".58"')+
      line(`M${pw/3} 0v${ph}M${pw*2/3} 0v${ph}M0 ${ph/2}h${pw}`,"#b6d2e8",.4,.65)))+
    path(`M${w*.13} 0H${w*.43}L${w*.7} ${h}H${w*.4}Z`,"#c7edff",'opacity=".16"'));
}

// Each section has its own front, gable and roof plane. This keeps the roof
// edges and the glazing aligned when the width, pitch or storey count changes.
function pitched(x,y,w,d,h,rise,{floors=2,neighbour=false,entry=true,chimney=false}={}) {
  const r=d/2, pitch=rise+r*.39;
  const front = group(`matrix(1 .26 0 1 ${x} ${y})`,
    rect(0,-h,w,h,neighbour?"#899fa3":"url(#sideWall)",neighbour?"":paint)+
    rect(0,-4,w,4,"#526568",'opacity=".58"')+
    rect(0,-h,w,6,"#132936",'opacity=".22"')+
    (entry ? door(7,-26,26) : wood(3,-h+4,10,h-4))+
    panes(entry?28:17,-25,w-(entry?34:22),19,w>80?3:2,neighbour)+
    (floors===2 ? panes(7,-h+9,w-14,15,w>74?4:2,neighbour) : "")+
    (w>78?wood(2,-h+4,4,h-4):"")+
    rect(w-2,-h,2,h,"#617980"));
  const end = group(`matrix(1 -.39 0 1 ${x+w} ${y+w*.26})`,
    path(`M0 0V${-h}L${r} ${-h-rise}L${d} ${-h}V0Z`,neighbour?"#a8b7b7":"url(#sunWall)",neighbour?"":paint)+
    rect(0,-3,d,3,"#50616b",'opacity=".33"')+
    wood(d-17,-h,11,h)+panes(8,-27,d-30,22,3,neighbour)+
    (floors===2 ? panes(9,-h+8,d-33,15,2,neighbour):"")+
    path(`M${r-9} ${-h+1}v-6l9 -9 9 9v6Z`,"url(#e78glass)",'stroke="#304757" stroke-width="1.3"'));
  const roof = group(`matrix(1 .26 ${-r/pitch} 1 ${x+r} ${y-h-pitch})`,
    rect(-3,0,w+6,pitch+2,"#405563")+
    repeat(Math.floor(w/6),i=>rect(i*6,0,.7,pitch,"#1a3445"))+
    (neighbour?repeat(6,i=>rect(-3,i*pitch/6,w+6,1,"#677985")):
      panels(3,3,w-6,pitch-5,Math.round(w/18),rise>29?3:2)));
  const verge = move(x+w,y+w*.26-h,
    line(`M-2 2L${r} ${-pitch}L${d+3} ${-d*.39+1}`,cream,6)+
    line(`M-3 0L${r} ${-pitch-2}L${d+4} ${-d*.39-1}`,slate,3.2));
  const stack = chimney ? move(x+w*.72+r,y-h-pitch+w*.72*.26,
    path("M0 1v-15l8 -3 7 2v14l-8 3Z","#985e48")+
    path("M7 2v-15l8 -2v14Z","#cb9066")+path("M-1 -14l9 -4 9 2-10 4Z",slate)):"";
  return front+end+stack+roof+verge+
    group(`matrix(1 .26 0 1 ${x-4} ${y-h})`, rect(0,0,w+5,4,slate)+rect(0,0,w+5,.8,"#83959e"));
}

function flat(x,y,w,d,levels,balconies) {
  const h=levels*29+4;
  const rail = (w,y)=>move(0,y,
    rect(-4,-10,w+4,9,"#81b5be",'opacity=".55"')+
    repeat(8,i=>rect(i*(w+3)/7-4,-11,1,10,slate))+
    rect(-5,-11,w+6,1.2,slate)+rect(-5,-2,w+6,3,cream)+rect(-4,1,w+4,2,"#566971"));
  const front = group(`matrix(1 .26 0 1 ${x} ${y})`,
    rect(0,-h,w,h,"url(#sideWall)",paint)+
    wood(3,-h,14,h)+repeat(levels,i=>move(0,-i*29,
      panes(21,-24,w-28,19,w>60?4:2,i===1&&balconies)+(i&&balconies?rail(w,0):"")))+door(5,-26,26));
  const side = group(`matrix(1 -.39 0 1 ${x+w} ${y+w*.26})`,
    rect(0,-h,d,h,"url(#sunWall)",paint)+
    repeat(levels,i=>move(0,-i*29,panes(6,-24,d-17,19,3,i===2)+rect(0,-2,d,2,cream)))+
    wood(d-8,-h,6,h));
  const top = group(`matrix(1 .26 1 -.39 ${x-5} ${y-h})`,
    rect(0,0,w+8,d+5,slate,'stroke="#b8c5ca" stroke-width="2"')+
    panels(6,5,w-5,d-8,Math.round(w/16),3));
  return front+side+top+line(`M${x-5} ${y-h+1}l${w+8} ${(w+8)*.26} ${d+5} ${-(d+5)*.39}`,cream,3.4);
}

export function residence(model,phase,tree) {
  const night=phase==="night", dusk=phase==="dusk";
  const tint=night?["#acb8cc","#6b8398","#748ca1","#445973"]:
    dusk?["#fff0ce","#e6bfac","#dec2b4","#ad9390"]:["#fffef9","#eee8db","#e1e9e9","#b3c9cf"];
  const material = (id,i)=>`<linearGradient id="${id}" x2=".28" y2="1"><stop stop-color="${tint[i]}"/><stop offset="1" stop-color="${tint[i+1]}"/></linearGradient>`;
  const houses = [
    () => flat(116,142,88,68,3,true),
    () => pitched(82,132,44,58,56,24,{neighbour:true,chimney:true})+
      pitched(126,143.44,53,58,56,24,{chimney:true})+
      pitched(179,157.22,43,58,56,24,{neighbour:true}),
    () => pitched(97,135,50,66,56,26,{neighbour:true,chimney:true})+
      pitched(147,148,65,66,56,26,{chimney:true}),
    () => pitched(130,143,78,67,37,35,{floors:1,chimney:true}),
    () => pitched(112,139,99,77,59,32,{chimney:true}),
    () => flat(94,132,72,76,3,false)+flat(166,150.72,53,70,2,false)
  ];
  return `<defs>${material("sunWall",0)}${material("sideWall",2)}</defs>`+
    path("M74 140L167 107 307 135 213 177Z","#143d45",'opacity=".16"')+
    path("M210 168L292 135 322 144 233 181Z",night?"#516972":"#bccacc")+
    repeat(5,i=>line(`M${222+i*14} ${170-i*6}l20 7`,"#6e868b",.7,.45))+
    houses[model]()+tree(89,144,.6)+tree(100,148,.38)+tree(148,159,.38)+tree(159,163,.28)+
    tree(306,132,.48)+tree(316,135,.31);
}
