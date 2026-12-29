"use client";
import { useState, useEffect } from "react";
import {
  Search,
  RefreshCw,
  MessageSquareText,
  ChevronRight,
  Quote,
} from "lucide-react";

type Summary = {
  id: string;
  question: string | null;
  answer: string;
  external_answer_id: string;
  delivered_at: string;
  status: string;
};
type Reference = {
  id: string;
  title: string;
  version_id: string;
  revision: number;
  kind: string;
  chunk_id: string | null;
};
type Detail = Summary & {
  sources: Reference[];
  model_ref: string | null;
  job: {
    state: string;
    result?: {
      limitations?: string[];
      completed: number;
      attempted: number;
      provider: string;
      model?: string;
      error_code?: string;
    };
  };
};
type Evidence = {
  id: string;
  quote: string;
  relation: string;
  version_id: string;
  chunk_id: string;
  start_offset: number;
  end_offset: number;
  verifier_version: string;
  scores: Record<string, number | null>;
};
type Claim = {
  id: string;
  text: string;
  kind: string;
  temporal_scope: string;
  occurrences: { start_offset: number; end_offset: number }[];
  extraction_status: string;
  evidence_status: string;
  evidence: Evidence[];
};
const label = (s: string) => s.toLowerCase().replaceAll("_", " ");
const date = (s: string) => new Date(s).toLocaleString();

export default function Answers({ token }: { token: string }) {
  const [query, setQuery] = useState(""),
    [filter, setFilter] = useState(""),
    [cursor, setCursor] = useState(""),
    [next, setNext] = useState(""),
    [rows, setRows] = useState<Summary[]>([]),
    [id, select] = useState(""),
    [detail, setDetail] = useState<Detail>(),
    [claims, setClaims] = useState<Claim[]>([]),
    [error, setError] = useState(""),
    [revision, reload] = useState(0),
    [loading, setLoading] = useState(true);
  useEffect(() => {
    const abort = new AbortController();
    async function load() {
      try {
        setError("");
        setLoading(true);
        const params = new URLSearchParams({ limit: "25" });
        if (query) params.set("q", query);
        if (filter) params.set("status", filter);
        if (cursor) params.set("cursor", cursor);
        const page = await read("answers?" + params, token, abort.signal);
        setRows(page.items);
        setNext(page.next_cursor || "");
        select((current) =>
          page.items.some((r: Summary) => r.id === current)
            ? current
            : page.items[0]?.id || "",
        );
      } catch {
        if (!abort.signal.aborted)
          setError(
            "Could not load answers. Check your connection and project key.",
          );
      } finally {
        if (!abort.signal.aborted) setLoading(false);
      }
    }
    const timer = setTimeout(load, 200);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [query, filter, cursor, revision, token]);
  useEffect(() => {
    setDetail(undefined);
    setClaims([]);
    if (!id) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function inspect() {
      try {
        const path = "answers/" + id;
        const record: Detail = await read(path, token, abort.signal);
        const result = await read(path + "/claims", token, abort.signal);
        if (abort.signal.aborted) return;
        setDetail(record);
        setClaims(result.items);
        setRows((old) => old.map((item) => (item.id === id ? record : item)));
        if (["queued", "running"].includes(record.job.state))
          timer = setTimeout(inspect, 1800);
      } catch {
        if (!abort.signal.aborted)
          setError("Could not load claim history. Refresh to try again.");
      }
    }
    inspect();
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [id, revision, token]);
  const info = detail?.job.result;
  return (
    <main>
      <div className="row">
        <h1>Answers</h1>
        <button onClick={() => reload((r) => r + 1)}>
          <RefreshCw /> Refresh
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      <section>
        <aside>
          <b>
            <MessageSquareText /> Delivered answers
          </b>
          <label className="search">
            <Search />
            <input
              type="search"
              aria-label="Search answers"
              maxLength={200}
              placeholder="Search answers"
              value={query}
              onChange={(e) => {
                setCursor("");
                setQuery(e.target.value);
              }}
            />
          </label>
          <select
            aria-label="Tracking status"
            value={filter}
            onChange={(e) => {
              setCursor("");
              setFilter(e.target.value);
            }}
          >
            <option value="">All tracking statuses</option>
            {[
              "queued",
              "completed",
              "partial",
              "untracked_evidence",
              "failed",
            ].map((s) => (
              <option key={s} value={s}>
                {label(s)}
              </option>
            ))}
          </select>
          <div className="answer-list">
            {rows.map((row) => (
              <button
                key={row.id}
                className={"item " + (row.id === id ? "selected" : "")}
                onClick={() => select(row.id)}
              >
                <div>
                  <div className="snippet">{row.question || row.answer}</div>
                  <small>
                    {label(row.status)} ·{" "}
                    {new Date(row.delivered_at).toLocaleDateString()}
                  </small>
                </div>
                <ChevronRight />
              </button>
            ))}
          </div>
          <div className="row">
            {cursor && (
              <button className="plain" onClick={() => setCursor("")}>
                First page
              </button>
            )}
            {next && (
              <button className="plain" onClick={() => setCursor(next)}>
                Next page
              </button>
            )}
          </div>
        </aside>
        <article>
          {detail && detail.id === id ? (
            <>
              <div className="row">
                <b>Delivered {date(detail.delivered_at)}</b>
                <em className={detail.status === "completed" ? "" : "warning"}>
                  {label(detail.status)}
                </em>
              </div>
              <h2 className="question">
                {detail.question || "Question withheld"}
              </h2>
              <pre>{detail.answer}</pre>
              <small>
                {detail.external_answer_id} ·{" "}
                {detail.model_ref || "Model unspecified"}
              </small>
              <h3>Recorded sources</h3>
              {detail.sources.length === 0 && (
                <p>No evidence was supplied with this answer.</p>
              )}
              {detail.sources.map((ref) => (
                <div key={ref.id} className="reference">
                  {ref.title} · v{ref.revision} · {ref.kind}
                  <small>
                    Version {ref.version_id} ·{" "}
                    {ref.chunk_id ? "Passage " + ref.chunk_id : "Document only"}
                  </small>
                </div>
              ))}
              <h3>
                <Quote /> Claims and evidence
              </h3>
              {info?.provider && (
                <p>
                  {info.completed} of {info.attempted} claims supported ·{" "}
                  {info.provider} {info.model}
                </p>
              )}
              {info?.limitations?.length ? (
                <div className="notice">
                  Incomplete tracking · {info.limitations.map(label).join(", ")}
                </div>
              ) : null}
              {info?.error_code && <p role="alert">{label(info.error_code)}</p>}
              {["queued", "running"].includes(detail.job.state) && (
                <p role="status">Analyzing recorded passages…</p>
              )}
              {claims.map((claim) => (
                <details key={claim.id} open>
                  <summary>{claim.text}</summary>
                  <small>
                    {label(claim.extraction_status)} · {claim.kind} ·{" "}
                    {label(claim.evidence_status)} {claim.temporal_scope}
                  </small>
                  <small>
                    Answer offsets{" "}
                    {claim.occurrences
                      .map((span) => span.start_offset + "–" + span.end_offset)
                      .join(", ")}
                  </small>
                  {!claim.evidence.length && (
                    <p>No matching passage recorded.</p>
                  )}
                  {claim.evidence.map((link) => {
                    const source = detail.sources.find(
                      (ref) => ref.version_id === link.version_id,
                    );
                    return (
                      <div className="quote" key={link.id}>
                        <b>
                          {source?.title} · v{source?.revision} ·{" "}
                          {label(link.relation)}
                        </b>
                        <blockquote>{link.quote}</blockquote>
                        <small>
                          Source offsets {link.start_offset}–{link.end_offset} ·{" "}
                          {link.verifier_version}
                        </small>
                        <small>
                          {Object.entries(link.scores)
                            .filter(([, n]) => n != null)
                            .map(([name, n]) => name + " " + n?.toFixed(3))
                            .join(" · ")}
                        </small>
                      </div>
                    );
                  })}
                </details>
              ))}
            </>
          ) : (
            <p className="empty">
              {loading || id
                ? "Loading answers…"
                : query || filter
                  ? "No matching answers."
                  : "No deliveries recorded. Run the SDK demo to track an answer."}
            </p>
          )}
        </article>
      </section>
    </main>
  );
}

async function read(path: string, token: string, signal: AbortSignal) {
  const response = await fetch("/v1/" + path, {
    signal,
    headers: { Authorization: "Bearer " + token },
    cache: "no-store",
  });
  if (!response.ok) throw Error();
  return response.json();
}
