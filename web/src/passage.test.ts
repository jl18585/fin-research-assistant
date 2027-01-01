import { parseServerTiming } from "./api";
import { findQuote, parseBlocks, rowIsQuoted, safeUrl } from "./passage";

// the shape the ingest pipeline stores (app/ingest/tables.py)
const TABLE = "Consolidated Statement of Income\n|  |  |\n|---|---|\n| (in millions) | 2022 |\n| Net Revenue | $86,392 |\nSee notes.";

test("a passage is split into paragraphs and tables, without empty or ruler rows", () => {
  expect(parseBlocks(TABLE)).toEqual([
    { kind: "text", text: "Consolidated Statement of Income" },
    { kind: "table", rows: [["(in millions)", "2022"], ["Net Revenue", "$86,392"]] },
    { kind: "text", text: "See notes." },
  ]);
});

test.each([
  ["| Net Revenue | $86,392 |", true],
  ["Net Revenue | $86,392", true],
  ["$86,392", true],
  ["| (in millions) | 2022 | Net Revenue | $86,392 |", true],
  ["Operating profit | $11,512", false],
  ["", false],
])("quote %j marks the Net Revenue row: %s", (quote, expected) => {
  expect(rowIsQuoted(["Net Revenue", "$86,392"], quote)).toBe(expected);
});

test("a quote is found across line breaks and with regex characters in it", () => {
  const text = "Revenue (net)\n was $5.2   billion.";
  const found = findQuote(text, "revenue (net) was $5.2 billion");
  expect(found && text.slice(...found)).toBe("Revenue (net)\n was $5.2   billion");
  expect(findQuote(text, "was $5x2 billion")).toBeNull();
  expect(findQuote(text, "  ")).toBeNull();
});

test("only https links are followed", () => {
  expect(safeUrl("https://www.sec.gov/x")).toBe("https://www.sec.gov/x");
  expect(safeUrl("javascript:alert(1)")).toBeNull();
  expect(safeUrl(null)).toBeNull();
});

test("Server-Timing is read by segment", () => {
  expect(parseServerTiming("parse;dur=4, retrieve;dur=13, total;dur=31")).toEqual({ parse: 4, retrieve: 13, total: 31 });
  expect(parseServerTiming(null)).toEqual({});
});
