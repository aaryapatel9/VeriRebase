"use client";
import { useState, useEffect } from "react";
import { GitCompareArrows } from "lucide-react";

type Block = {
  text: string;
  path: string[];
  start_offset: number;
  end_offset: number;
  chunk_id: string;
};
type Scores = { entailment: number; contradiction: number; neutral: number };
type Passage = {
  id: string;
  kind: string;
  classification: string;
  rationale: string;
  alignment_score: number | null;
  old: Block | null;
  new: Block | null;
  signals: {
    metadata?: Record<string, { old: unknown; new: unknown }>;
    new_to_old?: Scores;
    old_to_new?: Scores;
    cosine?: number;
    suggestion?: string;
  };
};
type Comparison = {
  status: string;
  backfill: boolean;
  revision: number;
  next_offset: number | null;
  passages: Passage[];
  summary?: {
    algorithm: string;
    counts: Record<string, number>;
    limitations: string[];
    error_code?: string;
    verifier?: string;
    nli_pairs: number;
    llm_calls: number;
  };
};
const label = (value: string) => value.replaceAll("_", " ");
function Side({ block, title }: { block: Block | null; title: string }) {
  return (
    <div>
      <b>{title}</b>
      {block ? (
        <>
          {block.path.length > 0 && <small>{block.path.join(" / ")}</small>}
          <pre>{block.text}</pre>
          <small>
            Offsets {block.start_offset}–{block.end_offset}
          </small>
        </>
      ) : (
        <p>No aligned passage</p>
      )}
    </div>
  );
}
function Predictions({ data, direction }: { data: Scores; direction: string }) {
  return (
    <small>
      {direction} · entailment {data.entailment.toFixed(3)} · contradiction{" "}
      {data.contradiction.toFixed(3)} · neutral {data.neutral.toFixed(3)}
    </small>
  );
}
function Change({ row }: { row: Passage }) {
  const signals = row.signals;
  return (
    <div className="change">
      <div className="row">
        <b>{label(row.kind)}</b>
        {row.kind !== row.classification && (
          <em className={row.classification !== "equivalent" ? "warning" : ""}>
            {label(row.classification)}
          </em>
        )}
      </div>
      {signals.metadata ? (
        Object.entries(signals.metadata).map(([key, v]) => (
          <div key={key}>
            <small>{label(key)}</small>
            <pre>
              {JSON.stringify(v.old)} → {JSON.stringify(v.new)}
            </pre>
          </div>
        ))
      ) : (
        <div className="sides">
          <Side title="Before" block={row.old} />
          <Side title="After" block={row.new} />
        </div>
      )}
      <p>{row.rationale}</p>
      {row.alignment_score !== null && (
        <small>
          Alignment {row.alignment_score.toFixed(3)}{" "}
          {signals.cosine != null && " · cosine " + signals.cosine.toFixed(3)}
        </small>
      )}
      {signals.new_to_old && (
        <Predictions direction="New → old" data={signals.new_to_old} />
      )}
      {signals.old_to_new && (
        <Predictions direction="Old → new" data={signals.old_to_new} />
      )}
      {signals.suggestion && (
        <small>Model suggestion · {label(signals.suggestion)}</small>
      )}
    </div>
  );
}
export default function Changes({
  token,
  source,
  latest,
  inspect,
}: {
  token: string;
  source: string;
  latest: number;
  inspect: (revision: number) => void;
}) {
  const [revision, choose] = useState(latest),
    [offset, setOffset] = useState(0),
    [data, setData] = useState<Comparison>(),
    [error, setError] = useState(false),
    [retry, refresh] = useState(0),
    [all, toggle] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    setData(undefined);
    setError(false);
    async function load() {
      try {
        const response = await fetch(
          "/v1/sources/" +
            source +
            "/changes?revision=" +
            revision +
            "&offset=" +
            offset,
          {
            signal: controller.signal,
            headers: { Authorization: "Bearer " + token },
            cache: "no-store",
          },
        );
        if (!response.ok) throw Error();
        const event: Comparison = (await response.json()).items[0];
        if (controller.signal.aborted) return;
        if (!event) throw Error();
        setData(event);
        if (["queued", "running"].includes(event.status))
          timer = setTimeout(load, 1600);
      } catch {
        if (!controller.signal.aborted) setError(true);
      }
    }
    load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [revision, offset, token, source, retry]);
  const summary = data?.summary;
  const rows =
    data?.passages.filter(
      (p) => all || p.kind !== "equivalent" || p.old?.text !== p.new?.text,
    ) || [];
  return (
    <div className="comparison">
      <div className="row">
        <h3>
          <GitCompareArrows /> Passage changes
        </h3>
        <select
          aria-label="Compare revisions"
          value={revision}
          onChange={(e) => {
            choose(Number(e.target.value));
            setOffset(0);
            toggle(false);
          }}
        >
          {Array.from({ length: latest - 1 }, (_, i) => (
            <option key={i} value={latest - i}>
              v{latest - i - 1} → v{latest - i}
            </option>
          ))}
        </select>
      </div>
      {error ? (
        <button onClick={() => refresh((r) => r + 1)}>
          Retry comparison lookup
        </button>
      ) : data?.status === "failed" ? (
        <p role="alert">Comparison failed · {summary?.error_code}</p>
      ) : !summary ? (
        <p role="status">Comparing revisions…</p>
      ) : (
        <>
          <div className="counts">
            {Object.entries(summary.counts).map(([k, n]) => (
              <span key={k}>
                {n} {label(k)}
              </span>
            ))}
          </div>
          <button onClick={() => inspect(revision)}>Inspect impact</button>
          <small>
            {summary.algorithm} · {summary.nli_pairs} NLI pairs ·{" "}
            {summary.llm_calls} LLM calls
            {data?.backfill ? " · historical backfill" : ""}
          </small>
          {summary.limitations.length > 0 && (
            <div className="notice">
              Limited analysis · {summary.limitations.map(label).join(", ")}
            </div>
          )}
          {summary.counts.equivalent > 0 && (
            <label>
              <input
                type="checkbox"
                checked={all}
                onChange={(e) => toggle(e.target.checked)}
              />{" "}
              Include unchanged passages
            </label>
          )}
          {rows.length ? (
            rows.map((p) => <Change key={p.id} row={p} />)
          ) : (
            <p>No changed passages on this page.</p>
          )}
          <div className="row">
            {offset > 0 && (
              <button className="plain" onClick={() => setOffset(offset - 100)}>
                Previous passages
              </button>
            )}
            {data?.next_offset != null && (
              <button
                className="plain"
                onClick={() => setOffset(data.next_offset!)}
              >
                Next passages
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
