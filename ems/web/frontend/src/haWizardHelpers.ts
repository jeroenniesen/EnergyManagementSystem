/** Pure helpers for the Home Assistant connection wizard (#263). */
import { tr } from "./i18n";

export type HaWizardStep =
  | "status"
  | "url"
  | "create_token"
  | "paste_token"
  | "test"
  | "pick"
  | "done";

export type HaProbeDevice = {
  id: string;
  name: string;
  kind: string;
};

export type HaProbeResult = {
  ok: boolean;
  url?: string;
  devices?: HaProbeDevice[];
  summary?: string;
  error?: string;
  warning?: string;
  message?: string;
};

const PRIVATE_HOST =
  /^(localhost|127\.0\.0\.1|\[::1\]|.*\.local|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)$/i;

/** Trim + strip a trailing slash. Does not validate scheme (see validateHaUrlClient). */
export function trimHaUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, "");
}

export type HaUrlClientCheck = {
  ok: boolean;
  normalized: string;
  error?: string;
  httpLanWarning?: boolean;
};

/** Client-side URL shape check before calling the probe. */
export function validateHaUrlClient(raw: string): HaUrlClientCheck {
  const normalized = trimHaUrl(raw);
  if (!normalized) {
    return { ok: false, normalized: "", error: tr("Vul het adres van Home Assistant in.", "Enter your Home Assistant address.") };
  }
  let parsed: URL;
  try {
    parsed = new URL(normalized);
  } catch {
    return {
      ok: false,
      normalized,
      error: tr("Dit adres klopt niet. Probeer http://homeassistant.local:8123.", "That doesn’t look like a URL. Try http://homeassistant.local:8123."),
    };
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return {
      ok: false,
      normalized,
      error: tr("Begin het adres met http:// of https://.", "Use http:// or https:// at the start of the address."),
    };
  }
  if (!parsed.hostname) {
    return { ok: false, normalized, error: tr("Het adres is niet compleet.", "The address needs a host name.") };
  }
  if (parsed.username || parsed.password) {
    return {
      ok: false,
      normalized,
      error: tr("Zet geen gebruikersnaam of wachtwoord in het adres. Gebruik een token.", "Don’t put a username or password in the address — use a long-lived token instead."),
    };
  }
  if (parsed.pathname && parsed.pathname !== "/") {
    return {
      ok: false,
      normalized,
      error: tr("Gebruik alleen het hoofdadres, zonder /api erachter.", "Use only the base address (no /api path)."),
    };
  }
  if (parsed.search || parsed.hash) {
    return {
      ok: false,
      normalized,
      error: tr("Gebruik alleen het hoofdadres, zonder ? of # erachter.", "Use only the base address (no ?query or #fragment)."),
    };
  }
  const host = parsed.hostname;
  const httpLanWarning =
    parsed.protocol === "http:" && !PRIVATE_HOST.test(host);
  return {
    ok: true,
    normalized: `${parsed.protocol}//${parsed.host}`,
    httpLanWarning,
  };
}

export function tokenCreateUrl(haBase: string): string {
  const base = trimHaUrl(haBase);
  return `${base}/profile/security`;
}

export function probeErrorMessage(result: HaProbeResult): string {
  switch (result.error) {
    case "invalid_token":
      return tr("Home Assistant accepteert deze token niet. Maak een nieuwe aan.", "Home Assistant rejected this token. Create a new one.");
    case "invalid_url":
      return tr("Dit adres klopt niet.", "This address is not valid.");
    case "not_home_assistant":
      return tr("Op dit adres draait geen Home Assistant.", "Home Assistant does not run at this address.");
    case "url_mismatch":
      return tr("Dit is een ander adres dan het bewaarde. Vul de token opnieuw in.", "This is not the saved address. Enter the token again.");
    case "tls_error":
      return tr("Het certificaat past niet bij dit adres. Gebruik het adres waarmee je Home Assistant zelf opent.", "The certificate does not match this address. Use the address you open Home Assistant with yourself.");
    default:
      return tr("Home Assistant geeft geen antwoord. Controleer het adres.", "Home Assistant does not respond. Check the address.");
  }
}

export function kindLabel(kind: string): string {
  if (kind === "washer") return tr("Wasmachine", "Washing machine");
  if (kind === "dryer") return tr("Droger", "Dryer");
  if (kind === "dishwasher") return tr("Vaatwasser", "Dishwasher");
  return tr("Apparaat", "Appliance");
}

/** Next step after a successful connect when devices were found. */
export function stepAfterSuccessfulTest(deviceCount: number): HaWizardStep {
  return deviceCount > 0 ? "pick" : "pick";
}
