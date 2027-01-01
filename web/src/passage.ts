/** Splitting a stored passage into paragraphs and tables, and finding the cited quote in it. */

export type Block = { kind: "text"; text: string } | { kind: "table"; rows: string[][] };

const ROW = /^\s*\|.*\|\s*$/;
const RULE = /^\s*\|(\s*:?-+:?\s*\|)+\s*$/;

export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  for (const line of text.split("\n")) {
    const last = blocks.at(-1);
    if (ROW.test(line)) {
      if (RULE.test(line)) continue;
      const cells = line.trim().slice(1, -1).split("|").map((cell) => cell.trim());
      if (cells.every((cell) => cell === "")) continue;
      if (last?.kind === "table") last.rows.push(cells);
      else blocks.push({ kind: "table", rows: [cells] });
    } else if (line.trim()) {
      blocks.push({ kind: "text", text: line.trim() });
    }
  }
  return blocks;
}

const squash = (s: string): string => s.replace(/[\s|]+/g, " ").trim().toLowerCase();

/** True when the quote is this table row, part of it, or several rows of which this is one. */
export function rowIsQuoted(row: string[], quote: string): boolean {
  const have = squash(row.join(" "));
  const want = squash(quote);
  if (!want || !have) return false;
  return have.includes(want) || (have.length >= 8 && want.includes(have));
}

/** [start, end) of the quote in the text, ignoring differences in white space and case; null when absent. */
export function findQuote(text: string, quote: string): [number, number] | null {
  const words = quote.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return null;
  const pattern = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
  const match = new RegExp(pattern, "i").exec(text);
  return match ? [match.index, match.index + match[0].length] : null;
}

/** Only https links are followed from data. */
export function safeUrl(url: string | null): string | null {
  return url?.startsWith("https://") ? url : null;
}
