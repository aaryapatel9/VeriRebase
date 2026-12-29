"use client";
import { useState, FormEvent } from "react";
import Changes from "./changes";
import Answers from "./answers";
import Impacts from "./impacts";
import {
  GitFork,
  Plus,
  FileText,
  LogOut,
  History,
  Search,
  ArrowRight,
  Layers,
  ChevronRight,
  RefreshCw,
  KeyRound,
} from "lucide-react";

type Source = {
  id: string;
  title: string;
  external_id: string;
  authority_rank: number | null;
  withdrawn: boolean;
  revision: number;
};
type Version = {
  id: string;
  revision: number;
  raw_content: string;
  created_at: string;
  change_intent: string;
  effective_from: string | null;
  scope: Record<string, string>;
  content_type: string;
};
const date = (v: string) =>
  new Date(v).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
const logo = (
  <strong>
    <GitFork size={25} />
    VeriRebase
  </strong>
);
export default function Home() {
  const [tab, setTab] = useState("sources");
  const [initial, focusChange] = useState<{
    source: string;
    revision: number;
  }>();
  const [key, setKey] = useState(""),
    [list, setList] = useState<Source[]>([]),
    [source, select] = useState<Source>(),
    [versions, setVersions] = useState<Version[]>([]),
    [mode, setMode] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [search, filter] = useState("");
  async function api(path: string, token: string, body?: object) {
    const response = await fetch("/v1/" + path, {
      method: body ? "POST" : "GET",
      cache: "no-store",
      headers: {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data)
      throw Error(data?.error?.message || "Could not reach API");
    return data;
  }
  async function pages(path: string, token: string) {
    let page = await api(path + "?limit=50", token);
    const items = page.items;
    while (page.next_cursor) {
      page = await api(path + "?limit=50&cursor=" + page.next_cursor, token);
      items.push(...page.items);
    }
    return items;
  }
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function load(token: string, id?: string) {
    const items: Source[] = await pages("sources", token);
    const current = items.find((s) => s.id === id) || items[0];
    const history = current
      ? await pages("sources/" + current.id + "/versions", token)
      : [];
    setKey(token);
    setList(items);
    select(current);
    setVersions(history);
    setMode("");
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    run(async () => {
      if (!key) return load(String(fields.key).trim());
      const editing = mode === "edit";
      const v = versions[0];
      const result = await api(
        editing ? "sources/" + source?.id + "/versions" : "sources",
        key,
        {
          ...fields,
          ...(!editing
            ? {
                authority_rank: fields.authority_rank
                  ? Number(fields.authority_rank)
                  : null,
              }
            : {}),
          effective_from: fields.effective_from
            ? new Date(String(fields.effective_from)).toISOString()
            : null,
          ...(editing
            ? { expected_previous_version_id: v.id, scope: v.scope }
            : {}),
        },
      );
      filter("");
      await load(key, result.source_id);

      if (result.status === "unchanged") setError("No changes detected.");
    });
  }
  const alert = error && <p role="alert">{error}</p>;
  if (!key)
    return (
      <main className="gate">
        <form onSubmit={submit}>
          {logo}
          <h1>Open your workspace</h1>
          <p>
            Use your project key to browse source history and compare revisions.
          </p>
          <label>
            <KeyRound size={16} /> Project API key
            <input
              type="password"
              name="key"
              placeholder="Enter API key"
              required
            />
          </label>
          {alert}
          <button disabled={busy}>
            Connect <ArrowRight />
          </button>
          <small>Local setup · Find LOCAL_KEY in .env</small>
        </form>
      </main>
    );
  return (
    <>
      <header>
        {logo}
        <nav>
          {["Sources", "Answers", "Impacts"].map((name) => (
            <button
              key={name}
              aria-pressed={tab === name.toLowerCase()}
              onClick={() => {
                focusChange(undefined);
                setTab(name.toLowerCase());
              }}
            >
              {name}
            </button>
          ))}
        </nav>
        <button className="plain" onClick={() => location.reload()}>
          <LogOut /> Disconnect
        </button>
      </header>
      {tab === "impacts" ? (
        <Impacts token={key} sources={list} initial={initial} />
      ) : tab === "answers" ? (
        <Answers token={key} />
      ) : (
        <main>
          <div className="row">
            <h1>Sources</h1>
            <button
              disabled={busy}
              onClick={() => {
                setMode("new");
                setError("");
              }}
            >
              <Plus /> Register source
            </button>
          </div>
          {alert}
          <section>
            <aside>
              <div className="row">
                <b>
                  <Layers /> Documents · {list.length}
                </b>
                <button
                  className="plain"
                  aria-label="Refresh"
                  disabled={busy}
                  onClick={() => run(() => load(key, source?.id))}
                >
                  <RefreshCw />
                </button>
              </div>
              <label className="search">
                <Search />
                <input
                  aria-label="Search sources"
                  placeholder="Search sources"
                  value={search}
                  onChange={(e) => filter(e.target.value)}
                />
              </label>
              {list
                .filter((s) =>
                  (s.title + " " + s.external_id)
                    .toLowerCase()
                    .includes(search.toLowerCase()),
                )
                .map((s) => (
                  <button
                    disabled={busy}
                    className={
                      s.id === source?.id && !mode ? "item selected" : "item"
                    }
                    key={s.id}
                    onClick={() => run(() => load(key, s.id))}
                  >
                    <FileText />
                    <div>
                      {s.title}
                      <small>{s.external_id}</small>
                    </div>
                    <ChevronRight />
                  </button>
                ))}
            </aside>
            <article>
              {mode ? (
                <form key={mode} onSubmit={submit}>
                  <h2>
                    {mode === "new"
                      ? "Register source"
                      : "Revise " + source?.title}
                  </h2>
                  {mode === "new" && (
                    <>
                      <label>
                        Title
                        <input name="title" maxLength={200} required />
                      </label>
                      <label>
                        External ID
                        <input name="external_id" maxLength={200} required />
                      </label>
                      <label>
                        Authority rank (1 is highest)
                        <input
                          name="authority_rank"
                          type="number"
                          min={1}
                          max={1000}
                          placeholder="Unknown"
                        />
                      </label>
                    </>
                  )}
                  <label>
                    Content
                    <textarea
                      name="content"
                      maxLength={200000}
                      required
                      defaultValue={
                        mode === "edit" ? versions[0].raw_content : ""
                      }
                    />
                  </label>
                  <label>
                    Format
                    <select
                      name="content_type"
                      defaultValue={
                        mode === "edit"
                          ? versions[0].content_type
                          : "text/plain"
                      }
                    >
                      <option>text/plain</option>
                      <option>text/markdown</option>
                    </select>
                  </label>
                  <label>
                    Change intent
                    <select name="change_intent">
                      <option value="unknown">Unknown</option>
                      <option value="prospective_update">
                        Prospective update
                      </option>
                      <option value="retroactive_correction">
                        Retroactive correction
                      </option>
                    </select>
                  </label>
                  <label>
                    Effective from (local time, optional)
                    <input type="datetime-local" name="effective_from" />
                  </label>
                  <div className="row">
                    <button
                      type="button"
                      className="plain"
                      onClick={() => setMode("")}
                    >
                      Cancel
                    </button>
                    <button disabled={busy}>
                      Save {mode === "edit" ? "revision" : "source"}
                    </button>
                  </div>
                </form>
              ) : source ? (
                <>
                  <div className="row">
                    <h2>{source.title}</h2>
                    <button disabled={busy} onClick={() => setMode("edit")}>
                      <Plus /> New revision
                    </button>
                  </div>
                  <small>
                    {source.external_id} · Authority{" "}
                    {source.authority_rank ?? "unknown"}{" "}
                    {source.withdrawn && "· Withdrawn"}
                  </small>
                  {versions.length > 1 && (
                    <Changes
                      key={versions[0].id}
                      token={key}
                      source={source.id}
                      latest={versions[0].revision}
                      inspect={(revision) => {
                        focusChange({ source: source.id, revision });
                        setTab("impacts");
                      }}
                    />
                  )}
                  <h3>
                    <History /> Version history
                  </h3>
                  {versions.map((v, i) => (
                    <details key={v.id} open={i === 0}>
                      <summary>
                        v{v.revision} {i === 0 && <em>Current</em>}{" "}
                        <time>{date(v.created_at)}</time>
                      </summary>
                      <small>
                        {v.change_intent.replaceAll("_", " ")} ·{" "}
                        {v.effective_from
                          ? "Effective " + date(v.effective_from)
                          : "No effective date"}
                      </small>
                      <pre>{v.raw_content}</pre>
                      <small>Version ID · {v.id}</small>
                    </details>
                  ))}
                </>
              ) : (
                <div className="empty">
                  <FileText size={38} />
                  <h2>Track your first document</h2>
                  <p>
                    Register a text or Markdown source to start its version
                    history.
                  </p>
                </div>
              )}
            </article>
          </section>
        </main>
      )}
    </>
  );
}
