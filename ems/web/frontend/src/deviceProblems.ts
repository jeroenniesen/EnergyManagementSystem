import { tr } from "./i18n";

/** What the server refused, in words. */
export const problems: Record<string, () => string> = {
  local_admin_required: () => tr("Dit kan alleen thuis als beheerder.", "Only at home as an administrator."),
  admin_required: () => tr("Dit kan alleen thuis als beheerder.", "Only at home as an administrator."),
  access_denied: () => tr("De stekker weigert de toegang. Koppel opnieuw.", "The plug refused access. Link it again."),
  relink_required: () => tr("Koppel de stekker eerst opnieuw.", "Link the plug again first."),
  locked: () => tr("De stekker is vergrendeld op aan.", "The plug is locked on."),
  switching_off: () => tr("Schakelen staat uit voor deze stekker.", "Switching is off for this plug."),
  in_role: () => tr("EMS rekent met deze stekker. Kies eerst een andere bron bij Waarmee EMS rekent.",
    "EMS calculates with this plug. First choose another source under What EMS calculates with."),
  in_use: () => tr("De laadpaal hangt aan deze meter. Pas dat eerst aan in Mijn huis.",
    "The charger depends on this meter. Change that in My home first."),
  already_used: () => tr("Deze meter is al gekoppeld.", "This meter is already linked."),
  meter_unavailable: () => tr("Geen energiemeter gevonden op dit adres.", "No energy meter found at this address."),
  limits_changed: () => tr("Elders gewijzigd. Je ziet nu de juiste waarde.", "Changed elsewhere. You now see the right value."),
  changed_elsewhere: () => tr("Elders gewijzigd. Probeer opnieuw.", "Changed elsewhere. Try again."),
  busy: () => tr("Even wachten en opnieuw proberen.", "Wait a moment and try again."),
};

export function refusal(status: number, detail: unknown): string {
  return problems[String(detail)]?.() ?? (status === 403 ? problems.admin_required()
    : tr("Niet opgeslagen. Probeer opnieuw.", "Not saved. Try again."));
}
