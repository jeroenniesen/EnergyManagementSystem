import base from "./playwright.config";
const cfg = { ...base, use: { ...(base as any).use, launchOptions: { executablePath: "/opt/pw-browsers/chromium" } } };
export default cfg;
