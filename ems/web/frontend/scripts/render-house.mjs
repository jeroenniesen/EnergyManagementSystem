// Run with node scripts/render-house.mjs after changing the illustration.
// Both apps bundle these same files. Data, arrows and labels are native overlays.
import { chromium } from "@playwright/test";
import { writeFile } from "node:fs/promises";

function illustration(phase) {
  const dark = phase === "night",
    dusk = phase === "dusk";
  const wall = dark ? "#82949e" : dusk ? "#e6c6ab" : "#fdfbf2",
    side = dark ? "#43586a" : dusk ? "#bb9782" : "#c7d6d6",
    glass = dark ? "#ffbd67" : dusk ? "#ffd691" : "#6394a1";
  const pane = (x, y) =>
    `<g transform="translate(${x} ${y})"><rect rx="1" width="17.3" height="12.4" fill="url(#e78pv)" stroke="#d4e4ee" stroke-width=".58"/><path d="M5.8 0V12.4M11.5 0V12.4M0 6.2H17.3" fill="none" stroke="#bfd6ee" opacity=".48" stroke-width=".48"/></g>`;
  const tree = (x, y, k) =>
    `<g transform="translate(${x} ${y}) scale(${k})"><ellipse cy="2" rx="11" ry="3" fill="#204854" opacity=".18"/><path d="M0 0v-22" stroke="#725239" stroke-width="2.8"/><path d="M0-51C-7-51-14-26-12-17Q-10-9 0-8Q14-8 12-24C11-34 7-51 0-51" fill="url(#e78tree)"/><path d="M0-10V-39M0-18l-7-6M0-28l5-5" fill="none" stroke="#174e47" opacity=".52"/></g>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="756" viewBox="0 0 400 252">
 <defs>
 <linearGradient id="e78pv" x2=".95" y2="1"><stop stop-color="#213653"/><stop offset=".62" stop-color="#316287"/><stop offset="1" stop-color="#234561"/></linearGradient>
 <linearGradient id="e78tree" x2="1" y2=".35"><stop stop-color="${dark ? "#4e7877" : "#9ed0a8"}"/><stop offset=".65" stop-color="#418573"/><stop offset="1" stop-color="#24655c"/></linearGradient>
 <linearGradient id="e78lawn" x2=".75" y2="1"><stop stop-color="${dark ? "#37535c" : "#d5e7cc"}"/><stop offset="1" stop-color="${dark ? "#1f3842" : "#a2cec3"}"/></linearGradient>
 <linearGradient id="e78glass" x2="1" y2="1"><stop stop-color="${glass}"/><stop offset=".55" stop-color="${dark || dusk ? "#ffdf95" : "#334f61"}"/><stop offset="1" stop-color="${glass}"/></linearGradient>
 <radialGradient id="e78glow"><stop stop-color="${dark ? "#9bc7ff" : "#fff4be"}" stop-opacity=".85"/><stop offset="1" stop-color="${dark ? "#6d93b7" : "#f9d189"}" stop-opacity="0"/></radialGradient>
 <filter id="e78blur" x="-30%" y="-70%" width="160%" height="260%"><feGaussianBlur stdDeviation="7"/></filter>
 </defs>
 <g>
 <circle cx="158" cy="58" r="80" fill="url(#e78glow)"/>
 <circle cx="158" cy="48" r="14" fill="${dark ? "#e7f2fe" : "#ffce65"}"/>
 <ellipse cx="198" cy="156" rx="137" ry="39" fill="#204655" opacity=".15" filter="url(#e78blur)"/>
 <path d="M54 132L189 84Q194 81 201 84L345 128V136Q345 141 337 143L210 197Q203 200 195 197L60 148Q54 146 54 140Z" fill="#81a9a4"/>
 <path d="M58 129L189 81Q194 78 203 81L340 126Q350 130 339 136L210 190Q203 193 195 190L58 140Q48 134 58 129" fill="url(#e78lawn)"/>
 <path d="M91 141L223 101L315 134L222 178Z" fill="#23403c" opacity=".14"/>
 ${tree(100, 127, 0.77)}${tree(115, 132, 1.08)}${tree(310, 125, 0.78)}${tree(294, 131, 1.22)}
 <path d="M150 141L246 110L322 139L227 182L141 151Z" fill="${side}"/>
 <path d="M208 171L291 137L313 145L227 181Z" fill="${wall}"/>
 <path d="M214 177l86-36m-80 39 85-36" fill="none" stroke="#879a99" stroke-width=".9"/>
 <path d="M219 123L258 78L291 100V137L219 165.8Z" fill="${wall}"/>
 <g transform="matrix(1 .25 0 1 124 102)">
 <rect width="95" height="40" fill="${side}"/>
 <rect x="8" y="7" width="75" height="28" fill="url(#e78glass)" stroke="#263b46" stroke-width="2"/>
 <path d="M22 7V35M36 7V35M59 7V35M71 7V35" stroke="#223d4b" stroke-width="2"/>
 <path d="M2 0H8V40H2ZM43 0H59V40H43Z" fill="#bc8d63"/>
 <path d="M47 0V40M51 0V40M55 0V40" stroke="#7f563b" stroke-width="1"/></g>
 <g transform="matrix(1 .25 -.92 1 158 52)">
 <rect width="100" height="46" fill="#445763"/>
 ${Array.from({ length: 14 }, (_, j) => `<path d="M${4.5 + j * 7} 0v46" stroke="#172c3a" stroke-width=".75" opacity=".6"/>`).join("")}
 <g transform="translate(6.75 4.375) scale(.96) ">${Array.from({ length: 15 }, (_, j) => pane((j % 5) * 18.2, Math.floor(j / 5) * 13.2)).join("")}<path d="M0 0H43L70 39H44Z" fill="#c7edff" opacity=".12"/></g></g>
 <path d="M115.68 98L215.68 123V128L115.68 103Z" fill="#263c48"/>
 <path d="M215.68 123L258 77L299 101V106L258 82L215.68 128Z" fill="#f3f1e7"/>
 <path d="M215.68 123L258 77L299 101" stroke="#2b4352" fill="none" stroke-width="3.2" stroke-linecap="round"/>
 <path d="M229 128l22-9v30l-22 9Z" fill="#996b4b"/><path d="M232 129l15-6v26l-15 6Z" fill="#51443a"/>
 <path d="M259 115l25-10v31l-25 10Z" fill="url(#e78glass)" stroke="#203946" stroke-width="2"/><path d="M271.5 110v31" stroke="#273d47" stroke-width="2"/>
 <path d="M247 108l12-15 12 7-1 4-23 9Z" fill="url(#e78glass)"/>
 <g transform="translate(112 138)">
 <path d="M0 0l11-4 18 5V29l-11 5-18-6Z" fill="#6a868a"/><path d="M0 0l18 5v29L0 28Z" fill="#fcfffa"/><path d="M0 0l11-4 18 5-11 4Z" fill="#e1edef"/>
 <path d="M3 9l12 3" stroke="#2a4749" stroke-width="4"/><path d="M3 9l12 3" stroke="#1bc890" stroke-width="3"/>
 <path d="M3 18l12 3M3 22l12 3" stroke="#bbc9c6" stroke-width="1"/></g>
 <g transform="translate(249 138) scale(.93)">
 <ellipse cx="36" cy="29" rx="41" ry="7" fill="#263f44" opacity=".26"/>
 <ellipse cx="18" cy="29" rx="6" ry="8" fill="#172c39"/><ellipse cx="58" cy="22" rx="6" ry="8" fill="#172c39"/>
 <path d="M0 23Q0 16 11 13L24 4Q29 0 38 1L58 5L74 17L76 23L51 34L22 30Z" fill="#bfd0d9" stroke="#778e98" stroke-width="1"/>
 <path d="M0 20L19 10L32 2Q36 0 43 2L58 5L74 17L49 27Z" fill="#f4fbfc"/>
 <path d="M15 13L27 5L40 3L52 7L42 16L26 14Z" fill="#263f53"/>
 <path d="M46 16L55 7L67 15L54 21Z" fill="#3c596a"/>
 <path d="M50 28L73 19" stroke="#546974" stroke-width="3"/><path d="M50 28L56 26M68 21L73 19" stroke="#b53a35" stroke-width="3"/>
 <ellipse cx="9" cy="25" rx="5" ry="7" fill="#142d39"/><ellipse cx="9" cy="25" rx="2.7" ry="4" fill="#93a6b0"/>
 <ellipse cx="40" cy="31" rx="5.6" ry="7" fill="#142d39"/><ellipse cx="40" cy="31" rx="3" ry="4" fill="#93a6b0"/></g>
 ${tree(151, 158, 0.43)}${tree(161, 162, 0.35)}
 </g>
 </svg>`;
}

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  for (const phase of ["day", "dusk", "night"]) {
    const data = await page.evaluate(async (svg) => {
      const img = new Image();
      img.src = "data:image/svg+xml," + encodeURIComponent(svg);
      await img.decode();
      const canvas = document.createElement("canvas");
      canvas.width = img.width;
      canvas.height = img.height;
      canvas.getContext("2d").drawImage(img, 0, 0);
      return canvas.toDataURL("image/webp", 0.98).split(",")[1];
    }, illustration(phase));
    await writeFile(
      new URL("../src/assets/home/" + phase + ".webp", import.meta.url),
      Buffer.from(data, "base64"),
    );
  }
} finally {
  await browser.close();
}
