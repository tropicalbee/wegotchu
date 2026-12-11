import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Bot, Check, Copy, Lock, Play, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Face, Sidebar } from "./Desktop";

// Design state only. The preset texts are the repo's real queries/explore files; the wired view gets names and Cypher
// from the backend (GET /query/presets) and every result from POST /query, so nothing here ships as data.
import dependents from "../../../queries/explore/dependents.cypher?raw";
import familyGraph from "../../../queries/explore/household_graph.cypher?raw";
import lastRun from "../../../queries/explore/last_run_cascade.cypher?raw";
import ledger from "../../../queries/explore/ledger.cypher?raw";
import messages from "../../../queries/explore/run_messages.cypher?raw";
import schema from "../../../queries/explore/schema.cypher?raw";
import whyRejected from "../../../queries/explore/why_rejected.cypher?raw";
import dependentsGraph from "../../../queries/explore/graph/dependents.cypher?raw";
import lastRunGraph from "../../../queries/explore/graph/last_run_cascade.cypher?raw";
import ledgerGraph from "../../../queries/explore/graph/ledger.cypher?raw";
import messagesGraph from "../../../queries/explore/graph/run_messages.cypher?raw";
import schemaGraph from "../../../queries/explore/graph/schema.cypher?raw";
import whyRejectedGraph from "../../../queries/explore/graph/why_rejected.cypher?raw";

// Each preset pairs its table query with the subgraph behind the answer, so every preset can be drawn.
const PRESETS = [
  { name: "Who absorbed the most", file: "ledger.cypher", cypher: ledger, graph: ledgerGraph },
  { name: "Last fix, hop by hop", file: "last_run_cascade.cypher", cypher: lastRun, graph: lastRunGraph },
  { name: "Why a plan was turned down", file: "why_rejected.cypher", cypher: whyRejected, graph: whyRejectedGraph },
  { name: "Who depends on whom", file: "dependents.cypher", cypher: dependents, graph: dependentsGraph },
  { name: "What the agents said", file: "run_messages.cypher", cypher: messages, graph: messagesGraph },
  { name: "What is in the graph", file: "schema.cypher", cypher: schema, graph: schemaGraph },
  { name: "The family as a graph", file: "household_graph.cypher", cypher: familyGraph, graph: familyGraph },
];

const MCP = `relate serve --mcp stdio \\
  --database relate-data/household \\
  --read-only=live`;

/** Ask the same graph from your own Claude, over MCP, read only. Opens from one quiet line. */
function OwnClaude({ onClose }: { onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(MCP.replace(/\\\n\s*/g, ""));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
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
          <h2 id="mcp-title" className="text-[1rem] font-semibold tracking-[-0.01em] text-ink">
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
        <p className="mt-2 text-[0.875rem] leading-relaxed text-ink-2">
          Connect Claude Code or Claude Desktop over MCP and ask in plain words, like “who covered most this month?”.
        </p>
        <div className="relative mt-4 rounded-xl border border-line bg-paper">
          <pre className="overflow-x-auto px-4 py-3.5 pr-12 font-mono text-[0.75rem] leading-[1.7] text-ink">{MCP}</pre>
          <button
            type="button"
            onClick={() => void copy()}
            aria-label={copied ? "Copied" : "Copy command"}
            className={cn(
              "absolute top-2.5 right-2.5 flex h-7 items-center gap-1.5 rounded-md px-1.5 text-[0.75rem] transition-colors",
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
        <ul className="mt-4 flex flex-col gap-1.5 text-[0.8125rem] text-ink-2">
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
  if (value.kind === "rel") return <span className="font-mono text-[0.75rem] text-ink-3">{value.type}</span>;
  return (
    <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap">
      <span className="text-[0.75rem] text-ink-3">{value.labels[0]}</span>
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
function useQuery() {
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
      const response = await fetch("/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cypher }),
      });
      const body = await response.json();
      if (id !== latest.current) return;
      setRan(cypher);
      if (body.detail) {
        setAnswer(null);
        setError(body.detail);
      } else setAnswer(body);
    } catch {
      if (id === latest.current) setError("Can’t reach wegotchu. Check your connection.");
    } finally {
      if (id === latest.current) setRunning(false);
    }
  }, []);
  return { answer, error, running, run, ran };
}

export function Explore() {
  const [active, setActive] = useState(PRESETS[0].file);
  const [text, setText] = useState(PRESETS[0].cypher.trim());
  const query = useQuery();
  const { run } = query;
  useEffect(() => {
    const start = new URLSearchParams(window.location.search).get("preset");
    const preset = PRESETS.find((q) => q.file === start) ?? PRESETS[0];
    setActive(preset.file);
    setText(preset.cypher.trim());
    void run(preset.cypher);
  }, [run]);
  const choose = (file: string) => {
    const preset = PRESETS.find((q) => q.file === file)!;
    setActive(file);
    setText(preset.cypher.trim());
    void run(preset.cypher);
  };
  const [mcp, setMcp] = useState(() => new URLSearchParams(window.location.search).has("mcp"));
  const [view, setView] = useState<"Table" | "Graph">(() =>
    new URLSearchParams(window.location.search).has("graph") ? "Graph" : "Table",
  );
  const preset = PRESETS.find((q) => q.file === active)!;
  // Untouched preset: draw its companion subgraph. Edited query: draw it only when it returns nodes.
  const edited = query.ran.trim() !== preset.cypher.trim();
  const drawQuery = edited ? query.ran : preset.graph;
  const drawable = !edited || Boolean(query.answer?.drawable);
  const [drawing, setDrawing] = useState(true);
  useEffect(() => setDrawing(true), [drawQuery, view]);
  // An answer made of nodes opens as a drawing; an answer of values opens as a table. Either can be switched.
  useEffect(() => {
    if (query.answer) setView(query.answer.drawable ? "Graph" : "Table");
  }, [query.answer]);
  const graph = view === "Graph" && drawable;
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
              "h-7 rounded-full px-3 text-[0.8125rem] transition-colors disabled:cursor-not-allowed disabled:opacity-40",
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
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 text-[0.875rem]">
        <LogoMark className="size-[1.375rem] text-ink" />
        <span className="text-ink-3">Our family</span>
        <span className="text-ink-3">/</span>
        <span className="text-ink">Explore</span>
        <span className="ml-auto flex items-center gap-3">
          <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">mock</span>
          <Face name="Sarah" className="size-7" />
        </span>
      </header>
      <div className="grid min-h-0 flex-1 grid-cols-[14rem_minmax(0,1fr)] xl:grid-cols-[15rem_minmax(0,1fr)]">
        <Sidebar active="Explore" />
        <main className={cn("min-h-0", graph ? "overflow-hidden" : "overflow-y-auto")}>
          <div
            className={cn(
              "mx-auto w-full px-8",
              graph ? "flex h-full max-w-[72rem] flex-col pt-5 pb-6" : "max-w-[52rem] pt-8 pb-10",
            )}
          >
            {graph ? (
              <div className="flex items-center gap-3">
                <span className="text-[0.875rem] text-ink">{PRESETS.find((q) => q.file === active)?.name}</span>
                <button
                  type="button"
                  onClick={() => setView("Table")}
                  className="text-[0.8125rem] text-ink-3 underline-offset-4 hover:text-ink hover:underline"
                >
                  Edit query
                </button>
                {toggle}
              </div>
            ) : (
            <>
            <h1 className="text-[1.25rem] font-semibold tracking-[-0.02em] text-ink">Explore the household graph</h1>
            <p className="mt-1 text-[0.875rem] text-ink-3">
              Every answer is a Cypher query on the family’s Relate graph, stored in{" "}
              <code className="font-mono text-[0.8125rem] text-ink-2">relate-data/household</code>.
            </p>

            <div className="mt-6 flex flex-wrap gap-1.5">
              {PRESETS.map((q) => (
                <button
                  key={q.file}
                  type="button"
                  aria-pressed={q.file === active}
                  onClick={() => choose(q.file)}
                  className={cn(
                    "h-8 rounded-full border px-3 text-[0.8125rem] transition-colors",
                    q.file === active ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                  )}
                >
                  {q.name}
                </button>
              ))}
            </div>

            <div className="mt-5 overflow-hidden rounded-xl border border-line-strong">
              <label htmlFor="cypher" className="sr-only">
                Cypher query
              </label>
              <div className="relative bg-pane">
                <pre
                  aria-hidden
                  className="pointer-events-none px-5 py-4 font-mono text-[0.78125rem] leading-[1.8] whitespace-pre-wrap text-ink-2"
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
                  className="absolute inset-0 block size-full resize-none bg-transparent px-5 py-4 font-mono text-[0.78125rem] leading-[1.8] text-transparent caret-ink outline-none selection:bg-raised selection:text-ink"
                />
              </div>
              <div className="flex h-11 items-center gap-2 border-t border-line bg-pane px-3 pl-5">
                <span className="flex items-center gap-1.5 text-[0.75rem] text-ink-3">
                  <Lock className="size-3.5" strokeWidth={1.75} />
                  Read only, up to 50 rows
                </span>
                <span className="ml-auto text-[0.75rem] text-ink-3">Ctrl + Enter</span>
                <Button
                  onClick={() => void run(text)}
                  disabled={query.running || !text.trim()}
                  className="h-8 rounded-full px-3.5 text-[0.8125rem] active:opacity-85"
                >
                  <Play className="size-3.5" strokeWidth={2} />
                  {query.running ? "Running..." : "Run"}
                </Button>
              </div>
            </div>

            <div className="mt-6 flex items-center gap-3">
              <span className="num text-[0.75rem] text-ink-3">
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
                  <iframe
                    key={drawQuery}
                    title="Query result drawn by Relate"
                    src={`/vizq?cypher=${encodeURIComponent(drawQuery)}`}
                    sandbox="allow-scripts allow-same-origin"
                    onLoad={() => setDrawing(false)}
                    className="size-full rounded-xl border border-line bg-pane"
                  />
                  {drawing && (
                    <div
                      role="status"
                      className="absolute inset-0 grid place-items-center rounded-xl border border-line bg-pane text-[0.8125rem] text-ink-3"
                    >
                      Drawing with Relate...
                    </div>
                  )}
                </div>
                <figcaption className="mt-2 text-[0.75rem] text-ink-3">
                  Drawn by Relate’s own <code className="font-mono text-ink-2">relate.viz</code>
                  {edited ? " from your query." : " from the part of the graph behind this answer."}
                </figcaption>
              </figure>
            ) : (
            query.error ? (
              <p role="alert" className="mt-3 rounded-xl border border-line bg-pane px-4 py-3 font-mono text-[0.8125rem] text-ink-2">
                {query.error}
              </p>
            ) : query.answer && query.answer.rows.length === 0 ? (
              <p className="mt-3 text-[0.875rem] text-ink-3">No rows. The graph has nothing that matches.</p>
            ) : query.answer ? (
              <div
                aria-busy={query.running}
                className={cn("mt-3 overflow-x-auto transition-opacity", query.running && "opacity-40")}
              >
                <table className="w-full text-left text-[0.875rem]">
                  <thead>
                    <tr className="border-b border-line text-[0.75rem] text-ink-3">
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
                                id && "font-mono text-[0.8125rem] text-ink-3",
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
              className="mt-8 flex items-center gap-2 text-[0.8125rem] text-ink-3 hover:text-ink"
            >
              <Bot className="size-4" strokeWidth={1.75} />
              Prefer plain words? Ask from your own Claude
              <ArrowRight className="size-3.5" strokeWidth={2} />
            </button>
            )}
          </div>
        </main>
      </div>
      {mcp && <OwnClaude onClose={() => setMcp(false)} />}
    </div>
  );
}