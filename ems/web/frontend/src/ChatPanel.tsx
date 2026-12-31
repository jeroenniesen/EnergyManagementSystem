// Ask-the-assistant chat. Questions are answered ONLY from the current dashboard/plan data
// (the backend grounds every answer + guards against invented numbers). Off unless AI is enabled.
import { useEffect, useRef, useState } from "react";

import { useI18n, locale } from "./i18n";
import { apiFetch } from "./auth";

type Msg = { role: "you" | "assistant"; text: string; source?: string };
type Faq = { key: string; question: string; answer: string; question_nl?: string; answer_nl?: string };

const euro = (value:number|null)=>value==null?"—":value.toLocaleString(locale(),{style:"currency",currency:"EUR"});

const SUGGESTIONS = [
  "Why isn't the battery charging right now?",
  "What's the plan for tonight?",
  "How much am I saving today?",
];

export function ChatPanel({ canOperate = true, openDay, weekAnswer }: { weekAnswer?: import("./RecentWeek").Day; canOperate?: boolean; openDay?: () => void } = {}) {
  const nl = useI18n().lang === "nl";
  const suggestions = nl ? [
    "Waarom laadt de batterij nu niet?",
    "Wat is het plan voor vanavond?",
    "Hoeveel bespaar ik vandaag?",
  ] : SUGGESTIONS;
  const [active, setActive] = useState<boolean | null>(null);
  const [language, setLanguage] = useState("English");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [faq, setFaq] = useState<Faq[]>([]);
  const [openFaq, setOpenFaq] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    apiFetch("/api/explainer")
      .then((r) => (r.ok ? r.json() : null))
      .then((b) => {
        if (b) {
          setActive(b.active);
          setLanguage(b.language ?? "English");
        }
      })
      .catch(() => setActive(false));
    // Grounded FAQ answers come from the deterministic plan/readiness — they work with AI off.
    apiFetch("/api/faq")
      .then((r) => (r.ok ? r.json() : null))
      .then((b) => b && setFaq(b.items ?? []))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (msgs.length) endRef.current?.scrollIntoView({ block: "nearest" });
  }, [msgs, busy]);

  async function send(q: string) {
    const question = q.trim();
    if (!question || busy || !canOperate) return;
    setInput("");
    setMsgs((m) => [...m, { role: "you", text: question }]);
    setBusy(true);
    try {
      const r = await apiFetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question }),
      });
      const b = await r.json();
      setMsgs((m) => [...m, { role: "assistant", text: b.answer ?? (nl ? "Geen antwoord ontvangen." : "(no answer)"), source: b.source }]);
    } catch {
      setMsgs((m) => [
        ...m,
        { role: "assistant", text: nl ? "De assistent is niet bereikbaar." : "Sorry — I couldn't reach the assistant.", source: "error" },
      ]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="chat" data-testid="chat" data-density-surface="chat" data-density-kind="card">
      <div className="override-head">
        <span className="metric-label">{nl ? "Vraag het EMS" : "Ask the assistant"}</span>
        {active === false && (
          <span className="badge badge-muted" data-testid="chat-off">{nl ? "AI uit" : "AI off"}</span>
        )}
      </div>

      {weekAnswer && <div className="day-panel">
        <b>{nl?"Waar komt mijn besparing vandaan?":"Where do my savings come from?"}</b>
        <p>{new Date(weekAnswer.day+"T12:00:00").toLocaleDateString(locale(),{dateStyle:"medium"})} · {" "}
          {weekAnswer.has_data && weekAnswer.saved_eur!=null ? <>
            {euro(weekAnswer.saved_eur)} {weekAnswer.provisional && (nl?"(voorlopig)":"(provisional)")}<br/>
            {nl?"Zonder batterij":"Without battery"} {euro(weekAnswer.baseline_cost_eur)} − {" "}
            {nl?"netkosten":"grid costs"} {euro(weekAnswer.grid_cost_eur)} − {" "}
            {nl?"slijtage":"wear"} {euro(weekAnswer.battery_cost_eur)}
          </> : nl?"Geen bedrag beschikbaar.":"No amount available."}
        </p>
        <p>{nl?"EMS vergelijkt dezelfde woning met en zonder batterij. De kosten van het net en slijtage gaan van de geschatte kosten zonder batterij af.":
          "EMS compares the same home with and without the battery. Grid costs and wear are subtracted from the estimate without the battery."}</p>
      </div>}
      {openDay && <div className="personal-links">
        <button type="button" className="btn-ghost" onClick={openDay}>
          {weekAnswer ? (nl?"Terug naar mijn week":"Back to my week") : (nl ? "Waarom kiest EMS hiervoor?" : "Why did EMS choose this?")} ›
        </button>
      </div>}
      {/* FAQ is interior chat-card content (not a density island; subordinate budget 0). */}
      {faq.length > 0 && (
        <div className="faq" data-testid="faq">
          <p className="chat-suggest-lead">
            {nl ? "Veelgestelde vragen" : "Quick answers"}
          </p>
          {faq.map((f) => (
            <div key={f.key} className="faq-item">
              <button
                type="button"
                className="chat-chip"
                data-testid={`faq-${f.key}`}
                aria-expanded={openFaq === f.key}
                onClick={() => setOpenFaq(openFaq === f.key ? null : f.key)}
              >
                {nl ? f.question_nl ?? f.question : f.question}
              </button>
              {openFaq === f.key && (
                <p className="faq-answer" data-testid={`faq-answer-${f.key}`}>
                  {nl ? f.answer_nl ?? f.answer : f.answer}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {active === false ? (
        <p className="plan-reason" data-testid="chat-disabled">
          {nl ? "Voor eigen vragen kun je AI-uitleg en chat inschakelen in Beheer."
            : "For free-form questions, turn on AI explanations and chat in Manage."}
        </p>
      ) : (
        <>
          <p className="chat-intro">
            {nl ? "Stel een vraag over je planning, prijzen of besparingen. EMS gebruikt je actuele dashboardgegevens."
              : "Ask about the plan, a decision, prices or savings. Answers use your current dashboard data."}
            {active && <span> {nl ? "Antwoordtaal" : "Answer language"} · {language}</span>}
          </p>
          <div className="chat-log" data-testid="chat-log">
            {msgs.length === 0 && (
              <div className="chat-empty">
                <p className="chat-suggest-lead">{nl ? "Voorbeeldvragen" : "Try asking…"}</p>
                <div className="chat-suggest">
                  {suggestions.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className="chat-chip"
                      disabled={!canOperate}
                      onClick={() => send(s)}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {msgs.map((m, i) => (
              <div key={i} className={`chat-msg chat-${m.role}`}>
                <span className="chat-who">{m.role === "you" ? (nl ? "Jij" : "You") : "EMS"}</span>
                <p className="chat-text">{m.text}</p>
              </div>
            ))}
            {busy && (
              <div className="chat-msg chat-assistant">
                <span className="chat-who">EMS</span>
                <p className="chat-text chat-typing" aria-label={nl ? "EMS typt" : "Assistant is typing"}>
                  <span /><span /><span />
                </p>
              </div>
            )}
            <div ref={endRef} />
          </div>
          <form
            className="chat-form"
            onSubmit={(e) => {
              e.preventDefault();
              send(input);
            }}
          >
            <input
              className="chat-input"
              data-testid="chat-input"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={nl ? "Stel een vraag…" : "Ask a question…"}
              disabled={busy || !canOperate}
              aria-label={nl ? "Je vraag" : "Your question"}
            />
            <button
              className="btn-primary"
              type="submit"
              disabled={busy || !input.trim() || !canOperate}
              data-testid="chat-send"
            >
              {nl ? "Versturen" : "Send"}
            </button>
          </form>
          {!canOperate && (
            <p className="advisor-hint" data-testid="chat-readonly-hint">
              {nl ? "Om vragen te versturen heb je een gebruikers- of beheerdersaccount nodig."
                : "Sending questions requires a user or admin account."}
            </p>
          )}
        </>
      )}
    </section>
  );
}
