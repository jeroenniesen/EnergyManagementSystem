// Today's /api/report slice the home screen reads (outcome tiles + hero synthesis). The score row
// that used to live on Thuis moved to Inzichten (dashboard redesign 2026-12-13).
export type Score = { key: string; label: string; value: number | null; explanation: string };
export type Report = {
  partial: boolean;
  series?: {start:string;samples:number;house_kwh:number}[];
  flows: {
    has_data: boolean;
    home_kwh?: number;
    grid_import_kwh?: number;
    solar_self_consumption_pct?: number | null;
  };
  scores: Score[];
};
