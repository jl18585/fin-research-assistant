import { useEffect, useRef, useState } from "react";
import { explain, type Api, type Passage } from "./api";
import { findQuote, parseBlocks, rowIsQuoted, safeUrl } from "./passage";

export function PassageView({ api, chunkId, quote }: { api: Api; chunkId: string; quote: string }) {
  const [passage, setPassage] = useState<Passage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let current = true;
    api.passage(chunkId).then(
      (p) => current && setPassage(p),
      (e: unknown) => current && setError(explain(e)),
    );
    return () => {
      current = false;
    };
  }, [api, chunkId]);

  // scroll the passage's own box, not the page
  useEffect(() => {
    const box = body.current;
    const mark = box?.querySelector<HTMLElement>("mark, .quoted");
    if (box && mark) box.scrollTop = mark.offsetTop - box.offsetTop - 48;
  }, [passage]);

  const link = safeUrl(passage?.source_url ?? null);
  return (
    <aside className="passage" aria-label="Source passage">
      {error && <p role="alert" className="alert">{error}</p>}
      {!error && !passage && <p role="status">Opening the source…</p>}
      {passage && (
        <>
          <header>
            <h2>
              {passage.company} {passage.form_type}, {passage.fiscal_period === "FY" ? "fiscal" : passage.fiscal_period} {passage.fiscal_year}
            </h2>
            {passage.section && <p>{passage.section}</p>}
            {link && (
              <a href={link} target="_blank" rel="noreferrer">
                Open the filing on sec.gov
              </a>
            )}
          </header>
          <div className="text" ref={body} tabIndex={0}>
            {parseBlocks(passage.text).map((block, i) =>
              block.kind === "table" ? (
                <div className="scroll" key={i}>
                  <table>
                    <tbody>
                      {block.rows.map((row, r) => (
                        <tr key={r} className={rowIsQuoted(row, quote) ? "quoted" : undefined}>
                          {row.map((cell, c) => (
                            <td key={c}>{cell}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Paragraph key={i} text={block.text} quote={quote} />
              ),
            )}
          </div>
        </>
      )}
    </aside>
  );
}

function Paragraph({ text, quote }: { text: string; quote: string }) {
  const found = findQuote(text, quote);
  if (!found) return <p>{text}</p>;
  const [start, end] = found;
  return (
    <p>
      {text.slice(0, start)}
      <mark>{text.slice(start, end)}</mark>
      {text.slice(end)}
    </p>
  );
}
