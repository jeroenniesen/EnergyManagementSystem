// The port stays at (158,135) for the animated cable on both platforms.
// Keep the full-size 640 × 277 geometry on the driveway too.
const models = [
  // Wheel centre, start and end of roof, height, rear quarter glass, B pillar.
  {front:361, rear:182, roof:231, top:53, pillar:218, radius:37}, // city hatch
  {front:422, rear:245, roof:284, top:63, pillar:275, radius:39}, // fastback
  {front:436, rear:241, roof:288, top:47, pillar:272, radius:43}, // crossover
  {front:463, rear:206, roof:316, top:38, pillar:295, radius:44}, // long SUV
];

function wheel(x,y,r,spokes) {
  return `<g transform="translate(${x} ${y}) skewY(8) scale(${r*.83/40} ${r/40})">
    <ellipse cx="9" cy="-2" rx="35" ry="40" fill="#08151f"/>
    <circle r="40" fill="url(#rubber)" stroke="#0a1a22" stroke-width="2"/>
    <circle r="31" fill="#162934" stroke="#516578" stroke-width="1.5"/>
    <circle r="28" fill="#081620" stroke="#899eaa" stroke-width="1.5"/>
    <circle r="18" fill="#152433"/>
    <path d="M-17 -12Q-26 0 -19 11L-12 9V-9Z" fill="#b15745"/>
    ${Array.from({length:spokes},(_,i)=>`<g transform="rotate(${i*360/spokes})">
      <path d="M-6 -4L-13 -23Q-6 -28 5 -26L7 -9Z" fill="#304756"/>
      <path d="M-4 -5L-13 -23L-9 -25L5 -12Z" fill="#73909e"/>
    </g>`).join("")}
    <circle r="10" fill="#1e303e" stroke="#597382" stroke-width="1.3"/>
    <circle r="4" fill="#142d39"/>
  </g>`;
}

export function bodywork(size) {
  const {front:f,rear:a,roof:b,top:t,pillar:p,radius:r}=models[size];
  const suv=size===3, hatch=size===0;
  const y=192+(size>=2?4:0), belt=108+(p-220)*.16;
  const tail = hatch||suv ? "M140 123Q146 109 157 96" : "M140 123Q140 110 176 96";
  const arch = `M166 168Q171 119 205 121Q237 122 246 178L${f-44} ${y+6}Q${f-39} ${y-r-8} ${f} ${y-r-6}Q${f+39} ${y-r-3} ${f+46} ${y+11}`;
  const light = [
    '<path d="M17 154Q41 163 68 156L121 145" stroke="#1b3648" stroke-width="8"/><path d="M18 153Q40 161 61 157L121 144" stroke="#e2ffff" stroke-width="3"/>',
    '<path d="M6 144Q31 156 60 156Q35 168 17 155ZM96 149L130 139L120 151Z" fill="#122636"/><path d="M13 149Q27 156 50 157M102 149L125 143" stroke="#f3ffff" stroke-width="3"/>',
    '<path d="M5 145Q34 155 61 153L132 139 124 148 61 161Q24 164 5 145" fill="#152432"/><path d="M12 149Q36 157 62 155L127 142" stroke="#d4fcff" stroke-width="2.8"/><path d="M16 150L36 155M112 145L126 142" stroke="white" stroke-width="4"/>',
    '<path d="M7 147Q36 157 62 153L132 140 126 151 64 163Q29 167 7 147Z" fill="#162939"/><path d="M14 150Q37 158 63 155L127 143" stroke="#e6ffff" stroke-width="3.3"/>'
  ][size];
  return `<g id="model" fill="none" stroke-linejoin="round" stroke-linecap="round">
    <ellipse cx="${(f+308)/2}" cy="199" rx="${(f-20)/2}" ry="33" transform="rotate(8 ${(f+308)/2} 199)" fill="url(#shadow)"/>
    <path d="M160 163L${f+22} 218l105 -20 -86 -70 -258 -20Z" fill="#07141c"/>
    <ellipse cx="${f+96}" cy="182" rx="31" ry="36" fill="#101c26"/>
    <path d="${tail}C${a-30} ${t+17} ${a} ${t} ${b} ${t}C${b+69} ${t-4} ${b+81} ${t-9} ${f+38} 106L${f+97} 118Q${f+135} 125 ${f+135} 156L${f+133} 184Q${f+132} 196 ${f+110} 201L${f+50} 215L153 168Q134 165 136 139Z" class="paint" fill="url(#metal)"/>
    <!-- Swept side glass and continuous panoramic roof. -->
    <path d="M${hatch||suv?157:177} 98C${a-22} ${t+11} ${a+2} ${t+1} ${b} ${t+3}C${b+31} ${t+8} ${f-63} 110 ${f-38} 133Q${p} ${belt-1} 166 100Z" fill="#081b28"/>
    <path d="M${hatch||suv?166:194} 95Q${a} ${t+13} ${p-4} ${t+10}L${p-10} ${belt-7}Z" fill="url(#glass)"/>
    <path d="M${p+5} ${t+10}Q${b+19} ${t+4} ${f-56} 124L${p+1} ${belt-5}Z" fill="url(#glass)"/>
    <path d="M${p+7} ${t+11}Q${b+20} ${t+8} ${f-75} 111L${p+29} ${belt-10}Z" fill="#c6edff" opacity=".14"/>
    <path d="M${a-18} ${t+13}Q${a+25} ${t-7} ${b+53} ${t-4}Q${b+87} ${t-2} ${f+38} 107L${f-37} 133C${f-85} 91 ${b+26} ${t+3} ${b-13} ${t+5}Z" fill="url(#glass)" stroke="#0a1c29" stroke-width="2.4"/>
    <path d="M${b-8} ${t+1}Q${b+61} ${t-6} ${b+75} ${t+9}L${f+3} 93L${f-35} 108Q${b+34} ${t+18} ${b-8} ${t+1}" fill="#b3d5eb" opacity=".16"/>
    <path d="M${f-18} 114L${f+32} 106L${b+76} ${t+9}Z" fill="#77b5d4" opacity=".12"/>
    <path d="M${hatch||suv?157:176} 96Q${a-6} ${t-6} ${b} ${t+3}Q${b+25} ${t+5} ${f-48} 122" stroke="#bdd5e2" stroke-width="1.7" opacity=".85"/>
    ${hatch||suv?`<path d="M${a-21} ${t+12}l32 -5 -25 11Z" fill="#132c37"/>`:""}
    <path d="M152 103C${p-32} 113 ${p} ${belt+5} ${f-36} 133L${f+37} 108L${f+85} 120L${f-42} 146L190 111Z" fill="url(#face)" class="paint"/>
    <path d="M158 105C${p} 116 ${f-96} 150 ${f-42} 142" stroke="#f7fcff" stroke-width="1.6" opacity=".68"/>
    <path d="M244 142Q${p+15} 179 ${f-38} 159L${f-47} 190L252 167Z" fill="#284059" opacity=".18"/>
    <path d="M255 167Q${p+28} 171 ${f-43} 155" stroke="#ffffff" stroke-width="1.6" opacity=".52"/>
    <path d="M${p} ${belt+2}q-7 14 -1 61M${f-48} 135l4 15 -7 41${hatch?"":"M211 109l9 15"}" stroke="#294355" opacity=".58" stroke-width="1.15"/>
    <path d="M${p+13} ${belt+9}l17 3 -3 2 -14 -2Z${hatch?"":"M229 114l15 2 -3 2 -12 -2Z"}" fill="#273c4d"/>
    <path d="M${f-66} 126l-15 -13 21 1q14 2 11 12l-9 4Z" fill="url(#metal)" class="paint"/>
    <path d="M${f-72} 123l21 3 6 -1 -7 8 -14 -3Z" fill="#132836"/>
    <path d="${arch}L${f+49} 217L144 167L138 149Z" fill="#142735"/>
    <path d="${arch}" stroke="${size>=2?"#1a2c39":"#8ca5b2"}" stroke-width="${size>=2?4:1.6}"/>
    <path d="M249 170L${f-47} 191L${f-47} 196L249 176Z" fill="#7793a2"/>
    <g transform="translate(${f} 0)">
      <path d="M-37 133L37 106L98 118Q122 124 131 138L54 157Z" fill="url(#face)" class="paint"/>
      <path d="M-21 134L39 109L90 119Q108 124 117 132Q58 126 34 145Z" fill="#ffffff" opacity=".21"/>
      <path d="M-15 145Q24 149 51 155L130 138Q142 165 130 188Q124 199 51 214L45 208Q41 161 -15 145Z" fill="url(#metal)" class="paint"/>
      ${light}
      <path d="M37 170l17 3 -4 19 -8 -4ZM126 155l5 -2 -1 22 -6 5Z" fill="#112735"/>
      <path d="M40 172l10 2M126 160l3 -1" stroke="#fff9df" stroke-width="2"/>
      <path d="M52 201L123 187L117 195L57 207Z" fill="#132a38"/>
      <path d="M41 210L53 214L118 197L112 203L52 220L37 217Z" fill="#354a55"/>
      <path d="M72 179l27 -5 -1 8 -26 5Z" fill="#d6e5ec"/>
    </g>
    <path d="M140 115l37 -3 -12 10 -29 3Z" fill="#d7464d"/>
    <path d="M143 118L168 115" stroke="#ffcbc0" stroke-width="3"/>
    ${wheel(206,161,r-3,[6,9,7,8][size])}${wheel(f,y,r,[6,9,7,8][size])}
    <circle cx="158" cy="135" r="8" fill="#203845" stroke="#c7dce4" stroke-width="2"/>
  </g>`;
}
