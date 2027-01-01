import type { Filing } from "./api";
import { safeUrl } from "./passage";

/** Which filings there are: one row per company, newest period last. */
export function Coverage({ filings }: { filings: Filing[] }) {
  const byCompany = new Map<string, Filing[]>();
  for (const f of filings) byCompany.set(f.company, [...(byCompany.get(f.company) ?? []), f]);
  return (
    <section aria-labelledby="coverage" className="coverage">
      <h2 id="coverage">
        {filings.length === 0 ? "No filings have been loaded yet" : `${filings.length} filings from ${byCompany.size} companies`}
      </h2>
      <dl>
        {[...byCompany].map(([company, list]) => (
          <div key={company}>
            <dt>{company}</dt>
            <dd>
              {[...list]
                .sort((a, b) => (a.report_date ?? "").localeCompare(b.report_date ?? ""))
                .map((f) => {
                  const label = f.fiscal_period === "FY" ? `FY ${f.fiscal_year}` : `${f.fiscal_period} ${f.fiscal_year}`;
                  const url = safeUrl(f.source_url);
                  return url ? (
                    <a key={f.doc_key} href={url} target="_blank" rel="noreferrer" aria-label={`${company} ${label} on sec.gov`}>
                      {label}
                    </a>
                  ) : (
                    <span key={f.doc_key}>{label}</span>
                  );
                })}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
