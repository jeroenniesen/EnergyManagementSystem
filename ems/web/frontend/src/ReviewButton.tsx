import { lazy, Suspense, useState } from "react";
import { createPortal } from "react-dom";
import { tr } from "./i18n";

const WeekReview = lazy(() => import("./WeekReview"));

export function ReviewButton({departure,zone}:{departure?:string;zone?:string}) {
  const [open,set] = useState(false);
  return <>
    <button type="button" className="btn-ghost" aria-haspopup="dialog" onClick={()=>set(true)}>
      {departure ? tr("Bekijk in de week","View in week") : tr("Laatste 7 dagen in detail","Last 7 days in detail")} ›
    </button>
    {open && createPortal(<Suspense fallback={<span role="status">{tr("Week ophalen…","Loading week…")}</span>}>
      <WeekReview departure={departure} zone={zone} close={()=>set(false)}/>
    </Suspense>,document.body)}
  </>;
}
