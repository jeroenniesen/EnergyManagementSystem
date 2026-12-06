// A home-screen score pill (B-32 "score pills"): a small ring on the left, the plain-language label
// + a short caption on the right. Compact — roughly a third the height of the old ring card — so the
// three scores read as one calm row rather than three competing hero cards. The whole pill is a
// button that opens the Insights tab; its accessible name carries the score value + copy.
import { ScoreRing } from "./ScoreRing";
import { scoreBand } from "./ScoreRing";
import { localized } from "./i18n";
import { ringLabel, scoreCaption, scoreHeadline } from "./scoreCopy";

const T = localized({
  nl: {
    early: "De dag is net begonnen",
    spokenEarly: (l: string) => `${l}: de dag is net begonnen — scores groeien mee met de zon. Open Inzichten`,
    spoken: (l: string, v: number | null, rest: string) =>
      `${l}-score: ${v == null ? "niet beschikbaar" : `${Math.round(v)} van 100`}${rest} — open Inzichten`,
  },
  en: {
    early: "The day's just starting",
    spokenEarly: (l: string) => `${l}: the day's just starting — scores build as the sun comes up. Open Insights`,
    spoken: (l: string, v: number | null, rest: string) =>
      `${l} score: ${v == null ? "not available" : `${Math.round(v)} out of 100`}${rest} — open Insights`,
  },
});

type Score = { key: string; label: string; value: number | null; explanation: string };

export function ScoreCard({
  score,
  onOpen,
  early = false,
}: {
  score: Score;
  onOpen: () => void;
  early?: boolean; // day-just-starting: a night reading isn't a failure — show a calm dash, not a red 0
}) {
  const value = early ? null : score.value;
  const headline = early ? "" : scoreHeadline(score.key, score.value);
  const caption = early ? T.early : scoreCaption(score.key, score.value);
  const band = scoreBand(value);
  const spoken = early
    ? T.spokenEarly(score.label)
    : T.spoken(score.label, score.value, `${headline ? `. ${headline}` : ""}${caption ? ` ${caption}` : ""}`);

  return (
    <button
      type="button"
      className={`score-pill score-${band}`}
      data-state={early ? "early" : undefined}
      data-testid={`score-card-${score.key}`}
      aria-label={spoken}
      title={headline}
      onClick={onOpen}
    >
      <ScoreRing
        value={value}
        label={ringLabel(score.key, score.label)}
        size={54}
        testId={`ring-${score.key}`}
      />
      <span className="sc-copy">
        {caption && <span className="sc-caption">{caption}</span>}
        {headline && <span className="sc-headline">{headline}</span>}
      </span>
    </button>
  );
}
