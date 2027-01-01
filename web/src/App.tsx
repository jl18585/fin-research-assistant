import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Api, ApiError, explain, type Answer, type Config, type Filing, type Orchestration, type Timed } from "./api";
import { AnswerView } from "./AnswerView";
import { Coverage } from "./Coverage";
import { PassageView } from "./PassageView";

const KEY_NAME = "fra-api-key";

interface Cited {
  chunkId: string;
  quote: string;
}

/** "PepsiCo, Inc." -> "PepsiCo", to read well inside a question. */
const shortName = (company: string): string => company.replace(/,? (Inc|Corp|Co|Ltd|Corporation|Company)\.?$/i, "");

/** Example questions about companies that are really in the collection. */
export function examples(filings: Filing[]): string[] {
  const annual = new Map<string, Filing>();
  for (const f of filings) {
    const seen = annual.get(f.company);
    if (f.form_type === "10-K" && (!seen || f.fiscal_year > seen.fiscal_year)) annual.set(f.company, f);
  }
  const [a, b, c] = [...annual.values()];
  const out: string[] = [];
  if (a) out.push(`What was ${shortName(a.company)}'s total revenue in fiscal ${a.fiscal_year}?`);
  if (b) out.push(`What was ${shortName(b.company)}'s net profit margin in fiscal ${b.fiscal_year}?`);
  if (a && c) out.push(`Which had the higher net income in fiscal ${a.fiscal_year}, ${shortName(a.company)} or ${shortName(c.company)}?`);
  if (b) out.push(`What will ${shortName(b.company)}'s revenue be in fiscal 2030?`);
  return out;
}

export function App() {
  const [key, setKey] = useState<string | null>(() => sessionStorage.getItem(KEY_NAME));
  const api = useMemo(() => new Api(key), [key]);
  const [config, setConfig] = useState<Config | null>(null);
  const [filings, setFilings] = useState<Filing[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [question, setQuestion] = useState("");
  const [orchestration, setOrchestration] = useState<Orchestration>("fixed");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Timed<Answer> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cited, setCited] = useState<Cited | null>(null);
  const running = useRef<AbortController | null>(null);

  const needsKey = config?.key_required === true && !key;

  useEffect(() => {
    let current = true;
    (async () => {
      try {
        const cfg = await api.config();
        if (!current) return;
        setConfig(cfg);
        if (cfg.key_required && !key) return;
        const docs = await api.filings();
        if (current) {
          setFilings(docs);
          setLoadError(null);
        }
      } catch (e) {
        if (!current) return;
        if (e instanceof ApiError && e.code === "unauthorized") {
          sessionStorage.removeItem(KEY_NAME);
          setKey(null);
        }
        setLoadError(explain(e));
      }
    })();
    return () => {
      current = false;
    };
  }, [api, key]);

  useEffect(() => () => running.current?.abort(), []);

  async function ask(text: string) {
    const q = text.trim();
    if (!q || busy) return;
    const controller = new AbortController();
    running.current = controller;
    setQuestion(q);
    setBusy(true);
    setError(null);
    setResult(null);
    setCited(null);
    try {
      const answer = await api.ask(q, orchestration, controller.signal);
      setResult(answer);
      const first = answer.data.claims.find((c) => c.citations.length > 0);
      if (first?.citations[0]) setCited({ chunkId: first.citations[0], quote: first.quote });
    } catch (e) {
      if (!controller.signal.aborted) setError(explain(e));
    } finally {
      if (running.current === controller) setBusy(false);
    }
  }

  function saveKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("key") ?? "").trim();
    if (!value) return;
    sessionStorage.setItem(KEY_NAME, value);
    setLoadError(null);
    setKey(value);
  }

  return (
    <>
      <header className="band top">
        <h1>Ask the filings</h1>
        <p>
          Answers from SEC 10-K and 10-Q filings. Each claim links to the passage it rests on, each calculation is shown,
          and when the filings do not say, the answer is that they do not.
        </p>

        {needsKey ? (
          <form className="ask" onSubmit={saveKey}>
            <label htmlFor="key">API key for this service</label>
            <div className="row">
              <input id="key" name="key" type="password" autoComplete="off" required />
              <button type="submit">Open</button>
            </div>
          </form>
        ) : (
          <form
            className="ask"
            onSubmit={(e) => {
              e.preventDefault();
              void ask(question);
            }}
          >
            <label htmlFor="question">Your question</label>
            <div className="row">
              <textarea
                id="question"
                rows={2}
                value={question}
                maxLength={config?.max_question_chars ?? 1000}
                placeholder="Name a company and a fiscal year or quarter"
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    void ask(question);
                  }
                }}
              />
              <button type="submit" disabled={busy || !question.trim()}>
                {busy ? "Reading…" : "Ask"}
              </button>
            </div>
            <fieldset>
              <legend>How to search</legend>
              <label>
                <input type="radio" name="how" checked={orchestration === "fixed"} onChange={() => setOrchestration("fixed")} />
                Fixed steps
              </label>
              <label>
                <input type="radio" name="how" checked={orchestration === "agent"} onChange={() => setOrchestration("agent")} />
                Agent, for questions over several filings
              </label>
            </fieldset>
          </form>
        )}
        {loadError && <p role="alert" className="alert">{loadError}</p>}
      </header>

      <main className="band">
        {busy && <p role="status" className="working">Searching the filings and checking the answer against them.</p>}
        {error && <p role="alert" className="alert">{error}</p>}
        {result && (
          <div className="desk">
            <AnswerView
              answer={result.data}
              filings={filings ?? []}
              timing={result.timing}
              selected={cited?.chunkId ?? null}
              onCite={(chunkId, quote) => setCited({ chunkId, quote })}
            />
            {cited && <PassageView key={`${cited.chunkId}:${cited.quote}`} api={api} chunkId={cited.chunkId} quote={cited.quote} />}
          </div>
        )}
        {!result && !busy && filings && filings.length > 0 && (
          <section aria-labelledby="try">
            <h2 id="try">Try one of these</h2>
            <ul className="examples">
              {examples(filings).map((q) => (
                <li key={q}>
                  <button type="button" onClick={() => void ask(q)}>{q}</button>
                </li>
              ))}
            </ul>
          </section>
        )}
        {filings && <Coverage filings={filings} />}
      </main>

      <footer className="band">
        {config && (
          <p>
            Model {config.model}, {config.retrieval} retrieval.
            {config.model.startsWith("stub") && " This deployment runs a stand-in model that only quotes the closest sentence."}
            {config.requests_per_minute ? ` Public demo: ${config.requests_per_minute} requests a minute.` : ""}
          </p>
        )}
        <p>Not investment advice. Check figures against the filing before you rely on them.</p>
      </footer>
    </>
  );
}
