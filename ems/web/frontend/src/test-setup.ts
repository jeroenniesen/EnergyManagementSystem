// Vitest setup: pin the UI language to Dutch (the default for this household app). Tests that
// cover English call setLangForTests("en") themselves and restore "nl".
import { setLangForTests } from "./i18n";

setLangForTests("nl");
