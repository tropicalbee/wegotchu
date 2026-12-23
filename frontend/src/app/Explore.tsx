import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Bot, Check, Copy, Lock, Play, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import api, { type Api } from "./api";
import { LaptopShell } from "./LaptopShell";
import { message } from "./useOnboarding";
import { COPY_FAILED, copyText } from "./copy";

// Presets are the repo's queries/explore files, served by GET /query/presets. Each pairs its table query with the
// subgraph behind the answer (`graph`), so a preset can be drawn even when its table is values only.
type Preset = { name: string; file: string; cypher: string; graph: string | null };

const MCP = `relate serve --mcp stdio \\
  --database relate-data/household \\
  --read-only=live`;

/** Ask the same graph from your own Claude, over MCP, read only. Opens from one quiet line. */
function OwnClaude({ onClose }: { onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const copy = async () => {
    const done = await copyText(MCP.replace(/\\\n\s*/g, ""));
    setCopied(done);
    setFailed(!done);
    if (done) window.setTimeout(() => setCopied(false), 2000);
  };
  return (
    <div className="fixed inset-0 z-20 flex items-center justify-center p-6">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-paper/70" />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="mcp-title"
        className="relative w-full max-w-[28rem] rounded-2xl border border-line-strong bg-pane p-6"
      >
        <header className="flex items-center gap-2.5">
          <Bot className="size-4 text-ink-2" strokeWidth={1.75} />
          <h2 id="mcp-title" className="text-title font-semibold tracking-[-0.01em] text-ink">
            Ask from your own Claude
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="ml-auto grid size-8 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
          >
            <X className="size-4" strokeWidth={2} />
          </button>
        </header>
        <p className="mt-2 text-body leading-relaxed text-ink-2">
          Connect Claude Code or Claude Desktop over MCP and ask in plain words, like “who covered most this month?”.
        </p>
        <div className="relative mt-4 rounded-xl border border-line bg-paper">
          <pre className="overflow-x-auto px-4 py-3.5 pr-12 font-mono text-caption leading-[1.7] text-ink">{MCP}</pre>
          <button
            type="button"
            onClick={() => void copy()}
            aria-label={copied ? "Copied" : "Copy command"}
            className={cn(
              "absolute top-2.5 right-2.5 flex h-7 items-center gap-1.5 rounded-md px-1.5 text-caption transition-colors",
              copied ? "text-fix-ink" : "text-ink-3 hover:bg-raised hover:text-ink",
            )}
          >
            {copied ? <Check className="size-3.5" strokeWidth={2.5} /> : <Copy className="size-3.5" strokeWidth={1.75} />}
            {copied && "Copied"}
          </button>
          <span aria-live="polite" className="sr-only">
            {copied ? "Command copied" : ""}
          </span>
        </div>
        {failed && <p role="alert" className="mt-2 text-caption text-ink-2">{COPY_FAILED}</p>}
        <ul className="mt-4 flex flex-col gap-1.5 text-caption text-ink-2">
          {["Read only: it can never change a plan", "Private notes stay sealed in each person’s store"].map((line) => (
            <li key={line} className="flex items-center gap-2">
              <Check className="size-3.5 shrink-0 text-ink-3" strokeWidth={2.25} />
              {line}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

const KEYWORDS = /\b(OPTIONAL MATCH|MATCH|WHERE|RETURN|ORDER BY|LIMIT|AS|DESC|WITH|UNWIND|AND|OR|NOT)\b/g;

/** Quiet Cypher colouring: clauses step back, names and values stay readable. */
function Highlighted({ code }: { code: string }) {
  const parts = code.split(KEYWORDS);
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <span key={i} className="text-ink-3">
            {part}
          </span>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}
type Answer = { columns: string[]; rows: Record<string, unknown>[]; ms?: number; truncated?: boolean; drawable?: boolean };

type GraphValue = { kind: "node"; labels: string[]; caption: string } | { kind: "rel"; type: string };

function isGraphValue(value: unknown): value is GraphValue {
  return typeof value === "object" && value !== null && ((value as GraphValue).kind === "node" || (value as GraphValue).kind === "rel");
}

/** A node reads as its label and name; a relationship as its type. Raw property bags never reach the table. */
function GraphCell({ value }: { value: GraphValue }) {
  if (value.kind === "rel") return <span className="font-mono text-caption text-ink-3">{value.type}</span>;
  return (
    <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap">
      <span className="text-caption text-ink-3">{value.labels[0]}</span>
      <span>{value.caption}</span>
    </span>
  );
}

function cell(value: unknown) {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** One read-only query against the household graph: the same request shape the backend's POST /query takes. */
function useQuery(client: Api) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);
  const [ran, setRan] = useState("");
  const latest = useRef(0);
  const run = useCallback(async (cypher: string) => {
    // Only the newest request may change the screen; a slow earlier answer is dropped.
    const id = ++latest.current;
    setRunning(true);
    setError("");
    try {
      const body = await client.post<Answer>("/query", { cypher });
      if (id !== latest.current) return;
      setRan(cypher);
      setAnswer(body);
    } catch (failure) {
      if (id !== latest.current) return;
      setRan(cypher);
      setAnswer(null);
      setError(message(failure));
    } finally {
      if (id === latest.current) setRunning(false);
    }
  }, [client]);
  return { answer, error, running, run, ran };
}

/** A drawing page lives on the backend origin behind a one-use ticket, so each drawing asks for a fresh one. */
function useDrawing(client: Api, cypher: string | null) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    setUrl("");
    setError("");
    if (!cypher) return;
    let active = true;
    client.post<{ url: string }>("/query/viz-ticket", { cypher }).then(
      (ticket) => { if (active) setUrl(ticket.url); },
      (failure) => { if (active) setError(message(failure)); },
    );
    return () => { active = false; };
  }, [client, cypher]);
  return { url, error };
}

export function Explore({ client = api }: { client?: Api }) {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [loadError, setLoadError] = useState("");
  const [active, setActive] = useState("");
  const [text, setText] = useState("");
  const query = useQuery(client);
  const { run } = query;
  useEffect(() => {
    let live = true;
    client.get<Preset[]>("/query/presets").then(
      (list) => {
        if (!live) return;
        setPresets(list);
        const start = new URLSearchParams(window.location.search).get("preset");
        const first = list.find((q) => q.file === start) ?? list[0];
        if (!first) return;
        setActive(first.file);
        setText(first.cypher.trim());
        void run(first.cypher);
      },
      (failure) => { if (live) setLoadError(message(failure)); },
    );
    return () => { live = false; };
  }, [client, run]);
  const choose = (file: string) => {
    const preset = presets.find((q) => q.file === file);
    if (!preset) return;
    setActive(file);
    setText(preset.cypher.trim());
    void run(preset.cypher);
  };
  const [mcp, setMcp] = useState(() => new URLSearchParams(window.location.search).has("mcp"));
  const [view, setView] = useState<"Table" | "Graph">(() =>
    new URLSearchParams(window.location.search).has("graph") ? "Graph" : "Table",
  );
  const preset = presets.find((q) => q.file === active);
  // Untouched preset: draw its companion subgraph. Edited query: draw it only when it returns nodes.
  const edited = !preset || query.ran.trim() !== preset.cypher.trim();
  const companion = edited ? null : preset.graph;
  const drawQuery = companion ?? query.ran;
  const drawable = Boolean(companion) || Boolean(query.answer?.drawable);
  const [drawing, setDrawing] = useState(true);
  useEffect(() => setDrawing(true), [drawQuery, view]);
  // An answer made of nodes opens as a drawing; an answer of values opens as a table. Either can be switched.
  useEffect(() => {
    if (query.answer) setView(query.answer.drawable ? "Graph" : "Table");
  }, [query.answer]);
  const graph = view === "Graph" && drawable;
  const frame = useDrawing(client, graph ? drawQuery : null);
  const toggle = (
    <div role="tablist" aria-label="Show result as" className="ml-auto flex rounded-full border border-line p-0.5">
      {(["Table", "Graph"] as const).map((v) => {
        const off = v === "Graph" && !drawable;
        return (
          <button
            key={v}
            type="button"
            role="tab"
            aria-selected={(v === "Graph") === graph}
            disabled={off}
            title={off ? "This answer is values only. Return nodes to draw it." : undefined}
            onClick={() => setView(v)}
            className={cn(
              "h-control-sm rounded-full px-3 text-caption transition-colors disabled:cursor-not-allowed disabled:opacity-40",
              (v === "Graph") === graph ? "bg-raised text-ink" : "text-ink-3 enabled:hover:text-ink",
            )}
          >
            {v}
          </button>
        );
      })}
    </div>
  );
  return (
    <>
      <LaptopShell active="Explore" client={client} mainClassName={graph ? "overflow-hidden" : "overflow-y-auto"}>
          <div
            className={cn(
              "mx-auto w-full px-8",
              graph ? "flex h-full max-w-[72rem] flex-col pt-5 pb-6" : "max-w-[52rem] pt-8 pb-10",
            )}
          >
            {graph ? (
              <div className="flex items-center gap-3">
                <span className="text-body text-ink">{edited ? "Your query" : preset?.name}</span>
                <button
                  type="button"
                  onClick={() => setView("Table")}
                  className="text-caption text-ink-3 underline-offset-4 hover:text-ink hover:underline"
                >
                  Edit query
                </button>
                {toggle}
              </div>
            ) : (
            <>
            <h1 className="text-heading font-semibold tracking-[-0.02em] text-ink">Explore the household graph</h1>
            <p className="mt-1 text-body text-ink-3">
              Every answer is a Cypher query on the family’s Relate graph, stored in{" "}
              <code className="font-mono text-caption text-ink-2">relate-data/household</code>.
            </p>

            <div className="mt-6 flex flex-wrap gap-1.5">
              {presets.map((q) => (
                <button
                  key={q.file}
                  type="button"
                  aria-pressed={q.file === active}
                  onClick={() => choose(q.file)}
                  className={cn(
                    "h-control-sm rounded-full border px-3 text-caption transition-colors",
                    q.file === active ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                  )}
                >
                  {q.name}
                </button>
              ))}
            </div>

            {loadError && (
              <p role="alert" className="mt-3 text-body text-ink-2">
                {loadError}
              </p>
            )}

            <div className="mt-5 overflow-hidden rounded-xl border border-line-strong">
              <label htmlFor="cypher" className="sr-only">
                Cypher query
              </label>
              <div className="relative bg-pane">
                <pre
                  aria-hidden
                  className="pointer-events-none px-5 py-4 font-mono text-caption leading-[1.8] whitespace-pre-wrap text-ink-2"
                >
                  <Highlighted code={text + "\n"} />
                </pre>
                <textarea
                  id="cypher"
                  spellCheck={false}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) void run(text);
                  }}
                  className="absolute inset-0 block size-full resize-none bg-transparent px-5 py-4 font-mono text-caption leading-[1.8] text-transparent caret-ink outline-none selection:bg-raised selection:text-ink"
                />
              </div>
              <div className="flex h-11 items-center gap-2 border-t border-line bg-pane px-3 pl-5">
                <span className="flex items-center gap-1.5 text-caption text-ink-3">
                  <Lock className="size-3.5" strokeWidth={1.75} />
                  Read only, up to 50 rows
                </span>
                <span className="ml-auto text-caption text-ink-3">Ctrl + Enter</span>
                <Button
                  onClick={() => void run(text)}
                  disabled={query.running || !text.trim()}
                  className="h-control-sm rounded-full px-3.5 text-caption active:opacity-85"
                >
                  <Play className="size-3.5" strokeWidth={2} />
                  {query.running ? "Running..." : "Run"}
                </Button>
              </div>
            </div>

            <div className="mt-6 flex items-center gap-3">
              <span className="num text-caption text-ink-3">
                {query.answer
                  ? `${query.answer.rows.length} ${query.answer.rows.length === 1 ? "row" : "rows"}${query.answer.ms !== undefined ? `, ${query.answer.ms} ms` : ""}`
                  : query.running
                    ? "Asking the graph..."
                    : ""}
              </span>
              {toggle}
            </div>
            </>
            )}

            {graph ? (
              <figure
                aria-busy={query.running}
                className={cn("mt-3 flex min-h-0 flex-1 flex-col transition-opacity", query.running && "opacity-40")}
              >
                <div className="relative min-h-0 flex-1">
                  {/* relate.viz needs allow-same-origin, so the drawing must come from the backend's origin, never the app's. */}
                  {frame.url && (
                    <iframe
                      key={frame.url}
                      title="Query result drawn by Relate"
                      src={frame.url}
                      sandbox="allow-scripts allow-same-origin"
                      onLoad={() => setDrawing(false)}
                      className="size-full rounded-xl border border-line bg-pane"
                    />
                  )}
                  {(drawing || !frame.url) && (
                    <div
                      role={frame.error ? "alert" : "status"}
                      className="absolute inset-0 grid place-items-center rounded-xl border border-line bg-pane text-caption text-ink-3"
                    >
                      {frame.error || "Drawing with Relate..."}
                    </div>
                  )}
                </div>
                <figcaption className="mt-2 text-caption text-ink-3">
                  Drawn by Relate’s own <code className="font-mono text-ink-2">relate.viz</code>
                  {edited ? " from your query." : " from the part of the graph behind this answer."}
                </figcaption>
              </figure>
            ) : (
            query.error ? (
              <p role="alert" className="mt-3 rounded-xl border border-line bg-pane px-4 py-3 font-mono text-caption text-ink-2">
                {query.error}
              </p>
            ) : query.answer && query.answer.rows.length === 0 ? (
              <p className="mt-3 text-body text-ink-3">No rows. The graph has nothing that matches.</p>
            ) : query.answer ? (
              <div
                aria-busy={query.running}
                className={cn("mt-3 overflow-x-auto transition-opacity", query.running && "opacity-40")}
              >
                <table className="w-full text-left text-body">
                  <thead>
                    <tr className="border-b border-line text-caption text-ink-3">
                      {query.answer.columns.map((column) => (
                        <th
                          key={column}
                          className={cn(
                            "py-2 pr-6 font-normal whitespace-nowrap last:pr-0",
                            typeof query.answer!.rows[0]?.[column] === "number" && "text-right",
                          )}
                        >
                          {column}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {query.answer.rows.map((row, i) => (
                      <tr key={i} className="border-b border-line align-top">
                        {query.answer!.columns.map((column, c) => {
                          const value = row[column];
                          const id = typeof value === "string" && /^[0-9a-f]{32}$/.test(value);
                          return (
                            <td
                              key={column}
                              title={id ? value : undefined}
                              className={cn(
                                "py-2.5 pr-6 last:pr-0",
                                c === 0 ? "text-ink" : "text-ink-2",
                                typeof value === "number" && "num text-right tabular-nums",
                                id && "font-mono text-caption text-ink-3",
                              )}
                            >
                              {id ? `${value.slice(0, 8)}…` : isGraphValue(value) ? <GraphCell value={value} /> : cell(value)}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null
            )}

            {!graph && (
            <button
              type="button"
              onClick={() => setMcp(true)}
              className="mt-8 flex items-center gap-2 text-caption text-ink-3 hover:text-ink"
            >
              <Bot className="size-4" strokeWidth={1.75} />
              Prefer plain words? Ask from your own Claude
              <ArrowRight className="size-3.5" strokeWidth={2} />
            </button>
            )}
          </div>
      </LaptopShell>
      {mcp && <OwnClaude onClose={() => setMcp(false)} />}
    </>
  );
}
