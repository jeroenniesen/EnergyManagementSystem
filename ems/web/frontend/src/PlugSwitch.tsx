import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { isOn, say, type HomeDevice } from "./AllDevices";
import { apiFetch } from "./auth";
import { refusal } from "./deviceProblems";
import { tr } from "./i18n";
import { toast } from "./toast";
import "./smartPlugs.css";

const HOT = ["iron", "heater", "airfryer", "kettle", "coffee", "microwave"];

/** Why a question comes first. */
export function reason(d: HomeDevice, on: boolean): string {
  if (on && HOT.includes(d.appliance ?? ""))
    return tr("Dit apparaat wordt heet. Is er iemand bij?", "This device gets hot. Is somebody there?");
  if (on) return "";
  switch (d.purpose === "appliance" ? d.appliance : "") {
    case "fridge": case "freezer":
      return tr("Eten kan bederven.", "Food can spoil.");
    case "washer": case "dryer": case "combo": case "dishwasher":
      return tr("Een programma dat draait, stopt halverwege.", "A running programme stops halfway.");
    case "network":
      return tr("Misschien valt je internet weg en is EMS niet meer bereikbaar.", "Your internet may go down, and EMS with it.");
    default:
      return tr("Alles op deze stekker valt uit.", "Everything on this plug loses power.");
  }
}

/** Can this plug be switched now? Undefined when it does not say or is not there. */
export function switchable(d: HomeDevice): boolean {
  return isOn(d) !== undefined && d.actions.some((a) => a.key === (isOn(d) ? "turn_off" : "turn_on"));
}

/** On or off with one tap. Only asks first when that matters, and once for permission. */
export function PlugSwitch({ device: d, reload, full = false }: {
  device: HomeDevice;
  reload: () => void;
  /** On the page of the device itself. In a list a locked plug only shows a lock. */
  full?: boolean;
}) {
  const real = isOn(d);
  const [want, aim] = useState<boolean>();
  const [asking, ask] = useState<{ on: boolean; first: boolean }>();
  const dialog = useRef<HTMLDialogElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const busy = useRef(false);
  useEffect(() => { if (!busy.current) aim(undefined); }, [d]);
  useEffect(() => { if (asking) dialog.current?.showModal(); }, [asking]);
  if (!switchable(d)) return null;
  if (!full && d.guard === "locked")
    return (
      <span className="ps-lock" role="img" aria-label={tr("Op slot. Open het apparaat om te schakelen.", "Locked. Open the device to switch it.")}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
      </span>
    );
  const on = want ?? real!;
  const name = say(d.name);

  async function send(to: boolean, allow = false) {
    if (busy.current) return;
    busy.current = true;
    aim(to);
    try {
      const r = await apiFetch("/api/settings/plugs/command", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: d.plug, action: to ? "turn_on" : "turn_off", confirm: true, ...(allow ? { allow } : {}) }),
      });
      if (!r.ok) {
        aim(undefined);
        toast({ bad: true, text: refusal(r.status, (await r.json().catch(() => ({}))).detail) });
        return;
      }
      toast({
        text: to ? tr(`${name} staat aan`, `${name} is on`) : tr(`${name} staat uit`, `${name} is off`),
        undo: d.guard === "direct" ? () => void send(!to) : undefined,
      });
      window.dispatchEvent(new Event("ems-plugs-updated"));
    } catch {
      aim(undefined);
      toast({ bad: true, text: tr("Geen verbinding met EMS.", "Unable to reach EMS.") });
    } finally {
      busy.current = false;
      reload();
    }
  }
  function tap() {
    if (busy.current) return;
    const to = !on;
    const action = d.actions.find((a) => a.key === (to ? "turn_on" : "turn_off"));
    const first = !d.switching;
    if (first || action?.ask) ask({ on: to, first });
    else void send(to);
  }
  const close = () => dialog.current?.close();
  const why = asking && (asking.first && d.guard === "direct" ? "" : reason(d, asking.on));
  return (
    <>
      <button ref={button} type="button" role="switch" className="ps" aria-checked={on} aria-busy={want !== undefined}
        aria-label={tr(`${name} aan of uit`, `${name} on or off`)} onClick={tap}><span /></button>
      {asking && createPortal(
        <dialog ref={dialog} className="ps-ask" aria-labelledby={"ps-" + d.id} onClose={() => { ask(undefined); button.current?.focus(); }}>
          <h3 id={"ps-" + d.id}>{asking.first
            ? tr(`Mag EMS ${name} aan en uit zetten?`, `May EMS turn ${name} on and off?`)
            : asking.on ? tr(`${name} aanzetten?`, `Turn on ${name}?`) : tr(`${name} uitzetten?`, `Turn off ${name}?`)}</h3>
          <p>{[why, asking.first && tr("Dit vragen we één keer.", "We ask this once.")].filter(Boolean).join(" ")}</p>
          <button type="button" className="ps-yes" onClick={() => { const { on: to, first } = asking; close(); void send(to, first); }}>
            {asking.first ? asking.on ? tr("Ja, en zet aan", "Yes, turn on") : tr("Ja, en zet uit", "Yes, turn off")
              : asking.on ? tr("Zet aan", "Turn on") : tr("Zet uit", "Turn off")}
          </button>
          <button type="button" onClick={close}>{tr("Nee", "No")}</button>
        </dialog>,
        document.body,
      )}
    </>
  );
}
