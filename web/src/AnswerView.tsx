import type { Answer, Calculation, Filing } from "./api";

interface Props {
  answer: Answer;
  filings: Filing[];
  timing: Record<string, number>;
  selected: string | null;
  onCite: (chunkId: string, quote: string) => void;
}

const SEGMENTS: Record<string, string> = {
  parse: "Reading the question",
  retrieve: "Search",
  rerank: "Reranking",
  model: "Model",
  tool: "Calculation",
  validate: "Checks",
};

/** "PepsiCo 10-K, FY 2022"; the filing's own key when it is not in the list. */
export function docLabel(key: string | null | undefined, filings: Filing[]): string {
  const f = filings.find((x) => x.doc_key === key);
  return f ? `${f.company} ${f.form_type}, ${f.fiscal_period} ${f.fiscal_year}` : key || "Source";
}

export function seconds(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function Calc({ calc, onCite }: { calc: Calculation; onCite: Props["onCite"] }) {
  return (
    <div className="calc">
      <h3>{calc.label || calc.formula || "Calculation"}</h3>
      <dl>
        {calc.inputs.map((input) => (
          <div key={input.name}>
            <dt>{input.name.replaceAll("_", " ")}</dt>
            <dd>
              {String(input.value)}
              {input.unit ? ` ${input.unit}` : ""}
              {input.chunk_id && (
                <button type="button" className="cite" onClick={() => onCite(input.chunk_id!, String(input.value))}>
                  source
                </button>
              )}
            </dd>
          </div>
        ))}
        <div className="total">
          <dt>{calc.expression || "result"}</dt>
          <dd>{calc.display || `${calc.value}${calc.unit ? ` ${calc.unit}` : ""}`}</dd>
        </div>
      </dl>
    </div>
  );
}

export function AnswerView({ answer, filings, timing, selected, onCite }: Props) {
  const docs = new Map(answer.sources.map((s) => [String(s.chunk_id), s.doc]));
  const parts = Object.entries(SEGMENTS).filter(([name]) => (timing[name] ?? 0) > 0);
  return (
    <article className="answer" aria-label="Answer">
      <p className="asked">{answer.question}</p>
      {answer.status === "abstained" ? (
        <>
          <h2>The filings do not answer this</h2>
          <p>{answer.abstain_reason || "No passage was found that supports an answer."}</p>
        </>
      ) : (
        <h2>{answer.answer}</h2>
      )}

      {answer.claims.length > 0 && (
        <ol className="claims">
          {answer.claims.map((claim, i) => (
            <li key={i}>
              {claim.text !== answer.answer && <p>{claim.text}</p>}
              <p className="cites">
                {claim.citations.map((id) => (
                  <button
                    key={id}
                    type="button"
                    className="cite"
                    aria-pressed={selected === id}
                    onClick={() => onCite(id, claim.quote)}
                  >
                    {docLabel(docs.get(id), filings)}
                  </button>
                ))}
              </p>
            </li>
          ))}
        </ol>
      )}

      {answer.calculations.map((calc, i) => (
        <Calc key={i} calc={calc} onCite={onCite} />
      ))}

      <p className="timing">
        {answer.cached
          ? "Served from an earlier, identical question."
          : parts.map(([name, label]) => `${label} ${seconds(timing[name]!)}`).join(" · ")}
      </p>
    </article>
  );
}
