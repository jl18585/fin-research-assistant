import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";

const CONFIG = {
  key_required: false, public_demo: true, model: "claude-haiku-5-5", retrieval: "hybrid",
  orchestrations: ["fixed", "agent"], max_question_chars: 1000, requests_per_minute: 6,
};
const FILING = {
  doc_key: "PEPSICO_2022_10K", company: "PepsiCo", ticker: "PEP", form_type: "10-K", fiscal_year: 2022, fiscal_period: "FY",
  report_date: "2022-12-31", source_url: "https://www.sec.gov/pep", passages: 3,
};
// taken from a recorded answer of the evaluated configuration (V3 held-out run, v3-m04)
const ANSWER = {
  id: 1, question: "How fast did PepsiCo's revenue grow in 2022?", status: "answered", cached: false,
  answer: "PepsiCo's net revenue grew 8.7% in 2022.",
  claims: [{ text: "Net revenue was $86,392 million in 2022.", citations: ["4945"], quote: "| Net Revenue | $86,392 | $79,474 |" }],
  calculations: [{
    label: "PepsiCo net revenue growth 2022", expression: "(current - prior) / prior", unit: "percent", value: "0.0870473", display: "8.7%",
    inputs: [{ name: "current", value: "86,392", unit: "USD millions", chunk_id: "4945" }, { name: "prior", value: "79,474", unit: "USD millions", chunk_id: "4945" }],
  }],
  abstain_reason: null, sources: [{ chunk_id: 4945, doc: "PEPSICO_2022_10K", section: null, type: "table" }],
};
const PASSAGE = {
  ...FILING, chunk_id: 4945, doc: "PEPSICO_2022_10K", section: "Item 8", page_start: null, type: "table",
  text: "| (in millions) | 2022 | 2021 |\n| Net Revenue | $86,392 | $79,474 |\n| Cost of sales | 40,576 | 37,075 |",
};

type Reply = { status?: number; body: unknown; headers?: Record<string, string> };
let replies: Record<string, Reply>;
let requests: { path: string; init: RequestInit }[];

beforeEach(() => {
  sessionStorage.clear();
  requests = [];
  replies = {
    "/v1/config": { body: CONFIG },
    "/v1/documents": { body: { documents: [FILING] } },
    "/v1/questions": { body: ANSWER, headers: { "Server-Timing": "retrieve;dur=180, model;dur=5600, total;dur=5800" } },
    "/v1/passages/4945": { body: PASSAGE },
  };
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    requests.push({ path, init });
    const reply = replies[path] ?? { status: 404, body: { error: { code: "not_found", message: "Not Found" } } };
    return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200, headers: reply.headers });
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function ask() {
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText("1 filings from 1 companies");
  await user.type(screen.getByLabelText("Your question"), "How fast did it grow?{Enter}");
  return user;
}

test("an answer shows its claims, its calculation and the quoted row of the source", async () => {
  await ask();
  expect(await screen.findByRole("heading", { name: ANSWER.answer })).toBeVisible();
  expect(screen.getByText("8.7%")).toBeVisible();
  expect(screen.getByText(/Search 180 ms · Model 5.6 s/)).toBeVisible();
  const passage = within(await screen.findByRole("complementary", { name: "Source passage" }));
  expect((await passage.findByText("Net Revenue")).closest("tr")).toHaveClass("quoted");
  expect(passage.getByText("Cost of sales").closest("tr")).not.toHaveClass("quoted");
  expect(passage.getByRole("link", { name: /sec.gov/ })).toHaveAttribute("href", "https://www.sec.gov/pep");
  const sent = requests.find((r) => r.path === "/v1/questions");
  expect(JSON.parse(String(sent?.init.body))).toEqual({ question: "How fast did it grow?", orchestration: "fixed" });
});

test("an input of a calculation opens its own source", async () => {
  const user = await ask();
  await user.click((await screen.findAllByRole("button", { name: "source" }))[1]!);
  const passage = within(screen.getByRole("complementary", { name: "Source passage" }));
  expect((await passage.findByText("$79,474")).closest("tr")).toHaveClass("quoted");
});

test("an abstention is shown as one, with its reason and no source panel", async () => {
  replies["/v1/questions"] = { body: { ...ANSWER, status: "abstained", answer: "", claims: [], calculations: [], sources: [], abstain_reason: "No filing covers 2030." } };
  await ask();
  expect(await screen.findByRole("heading", { name: "The filings do not answer this" })).toBeVisible();
  expect(screen.getByText("No filing covers 2030.")).toBeVisible();
  expect(screen.queryByRole("complementary")).toBeNull();
});

test.each([
  [429, "rate_limited", "at most 6 requests a minute; try again in 12 s", /try again in 12 s/],
  [504, "model_timeout", "timeout: no reply", /language model is not answering/],
])("HTTP %i %s is explained", async (status, code, message, expected) => {
  replies["/v1/questions"] = { status, body: { error: { code, message }, status: "failed" } };
  await ask();
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  expect(screen.queryByRole("article")).toBeNull();
});

test("without a public demo the page asks for a key, sends it, and forgets a refused one", async () => {
  replies["/v1/config"] = { body: { ...CONFIG, key_required: true, public_demo: false, requests_per_minute: null } };
  const accepted = replies["/v1/documents"]!;
  replies["/v1/documents"] = { status: 401, body: { error: { code: "unauthorized", message: "a valid API key is required" } } };
  const user = userEvent.setup();
  render(<App />);
  await user.type(await screen.findByLabelText("API key for this service"), "wrong{Enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("not accepted");
  expect(sessionStorage.length).toBe(0);

  replies["/v1/documents"] = accepted;
  await user.type(screen.getByLabelText("API key for this service"), "right{Enter}");
  expect(await screen.findByText("1 filings from 1 companies")).toBeVisible();
  expect(new Headers(requests.at(-1)?.init.headers).get("X-API-Key")).toBe("right");
});
