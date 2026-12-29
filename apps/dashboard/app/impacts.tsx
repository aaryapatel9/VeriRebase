"use client";
import { useEffect, useState } from "react";
import { RefreshCw, GitBranch, ChevronRight } from "lucide-react";

type Source = { id: string; title: string; revision: number };
type Job = {
  id: string;
  state: string;
  revision: number;
  result?: {
    linked: number;
    candidates: number;
    skipped: number;
    attempted: number;
    completed: number;
    unresolved_answers: number;
    truncated: boolean;
    error_code?: string;
  };
};
type Item = {
  id: string;
  verdict: string;
  claim: string;
  external_answer_id: string;
  job_id: string;
  change_event_id: string;
  algorithm_version: string;
};
type Passage = {
  title: string;
  version_id: string;
  revision: number;
  rank: number | null;
  effective_from: string | null;
  intent: string;
  quote?: string;
  relation?: string;
  chunk_id?: string;
  start_offset?: number;
  end_offset?: number;
  scope: Record<string, string>;
};
type Score = {
  chunk_id: string;
  method: string;
  entailment?: number;
  contradiction?: number;
  neutral?: number;
};
type Impact = Item & {
  question?: string;
  answer: string;
  rationale: string;
  candidate_reason: string;
  model_ref: string;
  evidence_json: { original: Passage[]; current: Passage[] };
  scores_json: Score[];
  evaluation_snapshot: {
    target: Passage;
    evaluated_at: string;
    delivered_at: string;
    limitations: string[];
    knowledge_scope: Record<string, string>;
  };
};
const verdicts = [
  "correction_required",
  "outdated",
  "historically_valid",
  "valid",
  "unsupported",
  "needs_review",
];
const label = (value: string) => value.replaceAll("_", " ");
const stamp = (value: string) => new Date(value).toLocaleString();
const badge = (v: string) => (
  <em className={["valid", "historically_valid"].includes(v) ? "" : "warning"}>
    {label(v)}
  </em>
);
function Evidence({
  rows,
  scores = [],
}: {
  rows: Passage[];
  scores?: Score[];
}) {
  return (
    <>
      {!rows.length && <p>No verified passage.</p>}
      {rows.map((row, i) => {
        const score = scores.find((s) => s.chunk_id === row.chunk_id);
        return (
          <div className="quote" key={i}>
            <b>
              {row.title} · v{row.revision}
            </b>
            <small>
              Authority {row.rank ?? "unknown"} ·{" "}
              {row.relation || "original support"}
            </small>
            {row.quote ? (
              <blockquote>{row.quote}</blockquote>
            ) : (
              <p>Supporting passage unavailable</p>
            )}
            <small>
              {row.effective_from
                ? "Effective " + stamp(row.effective_from)
                : "Effective date unknown"}{" "}
              · {label(row.intent)}
            </small>
            <small>
              Scope {JSON.stringify(row.scope)}{" "}
              {row.quote &&
                " · offsets " + row.start_offset + "–" + row.end_offset}
            </small>
            <small>Version {row.version_id}</small>
            {score && (
              <small>
                {label(score.method)}
                {score.entailment != null &&
                  " · entailment " +
                    score.entailment.toFixed(3) +
                    " · contradiction " +
                    score.contradiction?.toFixed(3) +
                    " · neutral " +
                    score.neutral?.toFixed(3)}
              </small>
            )}
          </div>
        );
      })}
    </>
  );
}

async function request(
  token: string,
  path: string,
  signal?: AbortSignal,
  body?: object,
) {
  const response = await fetch("/v1/" + path, {
    signal,
    method: body ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
      ...(body ? { "Idempotency-Key": crypto.randomUUID() } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const value = await response.json();
  if (!response.ok)
    throw Error(value?.error?.message || "Could not load analysis");
  return value;
}

export default function Impacts({
  token,
  sources,
  initial,
}: {
  token: string;
  sources: Source[];
  initial?: { source: string; revision: number };
}) {
  const [source, setSource] = useState(initial?.source || ""),
    [version, setVersion] = useState(initial?.revision || 0),
    [verdict, filter] = useState(""),
    [cursor, page] = useState(""),
    [next, setNext] = useState(""),
    [rows, setRows] = useState<Item[]>([]),
    [id, select] = useState(""),
    [record, show] = useState<Impact>(),
    [job, setJob] = useState<Job>(),
    [event, setEvent] = useState(""),
    [loading, setLoading] = useState(true),
    [error, setError] = useState(""),
    [tick, reload] = useState(0);
  const count = sources.find((s) => s.id === source)?.revision || 1;
  useEffect(() => {
    const controller = new AbortController(),
      signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        setLoading(true);
        setError("");
        setEvent("");
        setJob(undefined);
        const params = new URLSearchParams();
        if (source) params.set("source_id", source);
        if (verdict) params.set("verdict", verdict);
        if (cursor) params.set("cursor", cursor);
        if (source && version) {
          const changes = await request(
            token,
            "sources/" + source + "/changes?revision=" + version,
            signal,
          );
          const change = changes.items[0];
          if (!change || change.status === "failed")
            throw Error("The source comparison is unavailable.");
          if (!change.impact_job_id) {
            timer = setTimeout(load, 1800);
            return;
          }
          const current: Job = await request(
            token,
            "jobs/" + change.impact_job_id,
            signal,
          );
          if (signal.aborted) return;
          setJob(current);
          setEvent(change.id);
          if (["queued", "running"].includes(current.state)) {
            timer = setTimeout(load, 1800);
            return;
          }
          params.set("job_id", current.id);
        }
        const data = await request(token, "impacts?" + params, signal);
        if (signal.aborted) return;
        setRows(data.items);
        setNext(data.next_cursor || "");
        select((old) =>
          data.items.some((v: Item) => v.id === old)
            ? old
            : data.items[0]?.id || "",
        );
        setLoading(false);
      } catch (e) {
        if (!signal.aborted) {
          setError((e as Error).message);
          setLoading(false);
          setRows([]);
          select("");
        }
      }
    }
    load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [source, version, verdict, cursor, tick, token]);
  useEffect(() => {
    show(undefined);
    if (!id) return;
    const controller = new AbortController();
    request(token, "impacts/" + id, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) show(result);
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setError("Could not load impact evidence.");
      });
    return () => controller.abort();
  }, [id, tick, token]);
  async function rerun() {
    setLoading(true);
    setError("");
    try {
      await request(token, "analysis/jobs", undefined, {
        change_event_id: event,
      });
      page("");
      reload((t) => t + 1);
    } catch (e) {
      setError((e as Error).message);
      setLoading(false);
    }
  }
  const metrics = job?.result;
  const snapshot = record?.evaluation_snapshot;
  return (
    <main>
      <div className="row">
        <h1>Impact explorer</h1>
        <button onClick={() => reload((t) => t + 1)}>
          <RefreshCw /> Refresh
        </button>
      </div>
      <div className="impact-filters">
        <label>
          Source
          <select
            value={source}
            onChange={(e) => {
              setSource(e.target.value);
              setVersion(0);
              page("");
            }}
          >
            <option value="">All sources</option>
            {sources.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          Change
          <select
            disabled={count < 2}
            value={version}
            onChange={(e) => {
              setVersion(Number(e.target.value));
              page("");
            }}
          >
            <option value={0}>All analyses</option>
            {Array.from({ length: count - 1 }, (_, i) => (
              <option key={i} value={count - i}>
                v{count - i - 1} → v{count - i} · latest analysis
              </option>
            ))}
          </select>
        </label>
        <label>
          Verdict
          <select
            value={verdict}
            onChange={(e) => {
              filter(e.target.value);
              page("");
            }}
          >
            <option value="">All verdicts</option>
            {verdicts.map((v) => (
              <option value={v} key={v}>
                {label(v)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {error && <p role="alert">{error}</p>}
      {job ? (
        <div className="row reference">
          <div>
            <b>
              Analysis {job.revision} · {job.state}
            </b>
            {metrics && (
              <small>
                {metrics.error_code ||
                  `${metrics.linked} linked · ${metrics.candidates} candidates · ${metrics.skipped} skipped · ${metrics.completed} of ${metrics.attempted} resolved · ${metrics.unresolved_answers} pending or failed answers`}
                {metrics.truncated && " · coverage limited"}
              </small>
            )}
          </div>
          <button onClick={rerun} disabled={loading}>
            Reanalyze
          </button>
        </div>
      ) : (
        <small>
          Choose a source and change to inspect coverage or run a new analysis.
        </small>
      )}
      <section>
        <aside>
          <b>
            <GitBranch /> Recorded assessments
          </b>
          <div className="answer-list">
            {!loading &&
              rows.map((row) => (
                <button
                  className={id === row.id ? "item selected" : "item"}
                  key={row.id}
                  onClick={() => select(row.id)}
                >
                  <div>
                    <div className="snippet">{row.claim}</div>
                    <small>
                      {label(row.verdict)} · {row.algorithm_version}
                    </small>
                    <small>{row.external_answer_id}</small>
                  </div>
                  <ChevronRight />
                </button>
              ))}
          </div>
          <div className="row">
            {cursor && (
              <button className="plain" onClick={() => page("")}>
                First page
              </button>
            )}
            {next && !loading && (
              <button className="plain" onClick={() => page(next)}>
                Next page
              </button>
            )}
          </div>
        </aside>
        <article>
          {loading ? (
            <p role="status">Loading analysis…</p>
          ) : record && record.id === id && snapshot ? (
            <>
              <div className="row">
                <b>
                  {snapshot.target.title} · v{snapshot.target.revision}
                </b>
                {badge(record.verdict)}
              </div>
              <h2 className="question">{record.claim}</h2>
              <p>{record.rationale}</p>
              <small>Selected because · {label(record.candidate_reason)}</small>
              <small>
                Delivered {stamp(snapshot.delivered_at)} · evaluated{" "}
                {stamp(snapshot.evaluated_at)}
              </small>
              <small>
                Answer scope {JSON.stringify(snapshot.knowledge_scope)}
              </small>
              {snapshot.limitations.length > 0 && (
                <div className="notice">
                  {snapshot.limitations.map(label).join(", ")}
                </div>
              )}
              <details>
                <summary>Delivered answer</summary>
                <p>{record.question || "Question withheld"}</p>
                <pre>{record.answer}</pre>
              </details>
              <h3>Original evidence</h3>
              <Evidence rows={record.evidence_json.original} />
              <h3>Evidence at evaluation</h3>
              <Evidence
                rows={record.evidence_json.current}
                scores={record.scores_json}
              />
              <small>
                {record.algorithm_version} · {record.model_ref}
              </small>
              <small>Change {record.change_event_id}</small>
            </>
          ) : (
            <p className="empty">
              {id
                ? "Loading evidence…"
                : metrics?.skipped && !metrics.candidates
                  ? "All linked claims were disjoint from this change."
                  : "No assessments match this selection."}
            </p>
          )}
        </article>
      </section>
    </main>
  );
}
