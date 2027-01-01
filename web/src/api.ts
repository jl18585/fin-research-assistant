/** Types of the HTTP API (app/api/main.py) and one small client for it. */

export type Orchestration = "fixed" | "agent";

export interface Config {
  key_required: boolean;
  public_demo: boolean;
  model: string;
  retrieval: string;
  orchestrations: Orchestration[];
  max_question_chars: number;
  requests_per_minute: number | null;
}

export interface Filing {
  doc_key: string;
  company: string;
  ticker: string;
  form_type: string;
  fiscal_year: number;
  fiscal_period: string;
  report_date: string | null;
  source_url: string | null;
  passages: number;
}

export interface Claim {
  text: string;
  citations: string[];
  quote: string;
}

export interface CalcInput {
  name: string;
  value: number | string;
  unit?: string | null;
  chunk_id?: string | null;
}

export interface Calculation {
  formula?: string | null;
  expression?: string | null;
  inputs: CalcInput[];
  /** The exact value the program computed; `display` is the same value rounded for reading. */
  value: number | string;
  unit?: string | null;
  label?: string | null;
  display?: string | null;
}

export interface Source {
  chunk_id: number | string;
  doc: string | null;
  section: string | null;
  type: string | null;
}

export interface Answer {
  id: number;
  question: string;
  status: "answered" | "abstained";
  cached: boolean;
  answer: string;
  claims: Claim[];
  calculations: Calculation[];
  abstain_reason: string | null;
  sources: Source[];
}

export interface Passage {
  chunk_id: number;
  doc: string;
  company: string;
  form_type: string;
  fiscal_year: number;
  fiscal_period: string;
  source_url: string | null;
  section: string | null;
  page_start: number | null;
  type: string;
  text: string;
}

export interface Timed<T> {
  data: T;
  /** Milliseconds per segment, from the Server-Timing header. */
  timing: Record<string, number>;
}

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export function parseServerTiming(header: string | null): Record<string, number> {
  const out: Record<string, number> = {};
  for (const part of (header ?? "").split(",")) {
    const match = /^\s*([\w-]+)\s*;\s*dur=([\d.]+)/.exec(part);
    if (match?.[1]) out[match[1]] = Number(match[2]);
  }
  return out;
}

export class Api {
  constructor(private readonly key: string | null) {}

  private async call<T>(path: string, init: RequestInit = {}): Promise<Timed<T>> {
    const headers = new Headers(init.headers);
    if (this.key) headers.set("X-API-Key", this.key);
    if (init.body) headers.set("Content-Type", "application/json");
    let response: Response;
    try {
      response = await fetch(path, { ...init, headers });
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
      throw new ApiError("network", "The service cannot be reached. Check your connection and try again.", 0);
    }
    const body: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      const error = (body as { error?: { code?: string; message?: string } } | null)?.error;
      throw new ApiError(error?.code ?? "http_error", error?.message ?? `HTTP ${response.status}`, response.status);
    }
    return { data: body as T, timing: parseServerTiming(response.headers.get("Server-Timing")) };
  }

  async config(): Promise<Config> {
    return (await this.call<Config>("/v1/config")).data;
  }

  async filings(): Promise<Filing[]> {
    return (await this.call<{ documents: Filing[] }>("/v1/documents")).data.documents;
  }

  async passage(chunkId: string): Promise<Passage> {
    return (await this.call<Passage>(`/v1/passages/${encodeURIComponent(chunkId)}`)).data;
  }

  ask(question: string, orchestration: Orchestration, signal: AbortSignal): Promise<Timed<Answer>> {
    return this.call<Answer>("/v1/questions", {
      method: "POST",
      body: JSON.stringify({ question, orchestration }),
      signal,
    });
  }
}

/** What to tell a person about a failed request; the API's own message when it is already plain. */
export function explain(error: unknown): string {
  if (!(error instanceof ApiError)) return "Something went wrong in this page. Reload it and try again.";
  switch (error.code) {
    case "unauthorized":
      return "This API key was not accepted.";
    case "model_timeout":
    case "model_unavailable":
    case "model_rate_limited":
      return "The language model is not answering right now. Nothing was made up in its place; try again in a minute.";
    case "database_unavailable":
      return "The filings database is not available right now. Try again shortly.";
    default:
      return error.message;
  }
}
