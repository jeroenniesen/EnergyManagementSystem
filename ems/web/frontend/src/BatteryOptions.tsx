import { lazy, Suspense, useState } from "react";
import { tr } from "./i18n";
import { Icon } from "./icons";

const Editor = lazy(() => import("./BatteryEditor"));
export type OptionsProps = {
  onSaved: (patch: Record<string, number | boolean>) => void;
  winter: boolean;
};

export function BatteryOptions({ disabled, ...props }: OptionsProps & { disabled: boolean }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn" disabled={disabled} onClick={() => setOpen(true)}>
      <Icon name="battery-level" /> {tr("Batterijmodi vergelijken", "Compare battery modes")}
    </button>
    {open && <Suspense fallback={<p role="status">{tr("Laden…", "Loading…")}</p>}>
      <Editor {...props} close={() => setOpen(false)} />
    </Suspense>}
  </>;
}
