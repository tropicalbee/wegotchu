import { Check, HeartHandshake, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Persona } from "../landing/Persona";

// Design state: the seed disruption, the flat-calendar baseline against wegotchu, same model, same checks.

type Rule = { name: string; ok: boolean; note?: string };

const BASELINE_RULES: Rule[] = [
  {
    name: "No double booking",
    ok: false,
    note: "William drives Ellie to her 17:00 clinic, so he can’t be at school at 17:30. Ellie can’t drive herself.",
  },
  { name: "No child left alone", ok: true },
  { name: "Fixed plans stay put", ok: true },
  { name: "Drivers can drive", ok: true },
];

const GRAPH_RULES: Rule[] = [
  { name: "No double booking", ok: true },
  { name: "No child left alone", ok: true },
  { name: "Fixed plans stay put", ok: true },
  { name: "Drivers can drive", ok: true },
];

const FLAT = [
  "Sarah  15:00-17:00  Weekly sync",
  "Sarah  17:30        Pick up Sophie",
  "William  free from 16:00",
  "Ellie  17:00-18:00  Clinic",
  "Emma  17:00-18:00  Gym",
];

function Rules({ rules }: { rules: Rule[] }) {
  return (
    <ul className="divide-y divide-line">
      {rules.map((r) => (
        <li key={r.name} className="py-2.5">
          <p className="flex items-center gap-2.5 text-[0.875rem]">
            {r.ok ? (
              <Check className="size-4 shrink-0 text-ink-3" strokeWidth={2.25} aria-label="Pass" />
            ) : (
              <X className="size-4 shrink-0 text-ink" strokeWidth={2.5} aria-label="Fail" />
            )}
            <span className={r.ok ? "text-ink-2" : "text-ink"}>{r.name}</span>
            {!r.ok && (
              <Badge variant="outline" className="ml-auto h-6 rounded-full border-dashed border-ink-2 px-2.5 text-[0.75rem] text-ink">
                Broken
              </Badge>
            )}
          </p>
          {r.note && <p className="mt-1 pl-[1.625rem] text-[0.8125rem] text-ink-2">{r.note}</p>}
        </li>
      ))}
    </ul>
  );
}

function Label({ children }: { children: React.ReactNode }) {
  return <p className="text-[0.8125rem] text-ink-3">{children}</p>;
}

/** A tiny household graph: what the graph side could see that the flat list could not. */
function MiniGraph() {
  const n = { s: [40, 30], so: [220, 30], w: [130, 92], e: [220, 150] } as const;
  const label = "fill-ink-3 font-mono text-[10px]";
  return (
    <svg viewBox="0 0 260 180" className="mx-auto h-[9.5rem] w-full max-w-[17rem]" aria-label="Sophie depends on a driver; William drives Ellie, who can’t drive">
      <line x1={n.s[0]} y1={n.s[1]} x2={n.so[0]} y2={n.so[1]} stroke="var(--ink-3)" strokeDasharray="4 4" />
      <text x={130} y={22} textAnchor="middle" className={label}>
        PICKS_UP, broken
      </text>
      <line x1={n.w[0]} y1={n.w[1]} x2={n.e[0]} y2={n.e[1]} stroke="var(--ink-2)" strokeWidth={1.5} />
      <text x={186} y={112} className={label}>
        DRIVES
      </text>
      <line x1={n.w[0]} y1={n.w[1]} x2={n.so[0]} y2={n.so[1]} stroke="var(--fix)" strokeWidth={2} />
      <text x={182} y={66} className="fill-fix-ink font-mono text-[10px]">
        NEW
      </text>
      {(
        [
          ["S", n.s],
          ["So", n.so],
          ["W", n.w],
          ["E", n.e],
        ] as const
      ).map(([t, [x, y]]) => (
        <g key={t}>
          <circle cx={x} cy={y} r={15} fill="var(--raised)" stroke="var(--line-strong)" strokeWidth={1.25} />
          <text x={x} y={y + 4} textAnchor="middle" className="fill-ink text-[11px] font-medium">
            {t}
          </text>
        </g>
      ))}
    </svg>
  );
}

function Side({
  tone,
  title,
  who,
  sawLabel,
  saw,
  answer,
  rules,
  verdict,
  extra,
}: {
  tone: "flat" | "graph";
  title: string;
  who: string;
  sawLabel: string;
  saw: React.ReactNode;
  answer: string;
  rules: Rule[];
  verdict: string;
  extra?: React.ReactNode;
}) {
  const graph = tone === "graph";
  return (
    <section className="flex w-full min-w-0 flex-col">
      <header className="flex items-center gap-2.5">
        <Persona who={who} className="size-5" />
        <h2 className="text-[1rem] font-semibold tracking-[-0.01em] text-ink">{title}</h2>
      </header>

      <div className="mt-5">
        <Label>{sawLabel}</Label>
        <div className="mt-2 h-[10.5rem] rounded-xl border border-line bg-paper px-4 py-3">{saw}</div>
      </div>

      <div className="mt-6">
        <Label>Its answer</Label>
        <p className="mt-1.5 text-[1.0625rem] leading-snug font-medium text-ink">{answer}</p>
        {extra}
      </div>

      <div className="mt-6">
        <Label>Checked in a copy of the household, same four rules</Label>
        <div className="mt-1">
          <Rules rules={rules} />
        </div>
      </div>

      <p
        className={cn(
          "mt-auto flex items-center gap-2 rounded-xl px-4 py-3.5 text-[0.9375rem] font-medium",
          graph ? "bg-fix-soft text-fix-ink" : "border border-dashed border-ink-2 text-ink",
        )}
      >
        {graph ? <Check className="size-4 shrink-0" strokeWidth={2.5} /> : <X className="size-4 shrink-0" strokeWidth={2.5} />}
        {verdict}
      </p>
    </section>
  );
}

export function CompareRun() {
  return (
    <div className="flex min-h-dvh items-start justify-center bg-paper px-0 py-0 sm:px-6 sm:py-10">
      <div className="w-full max-w-[72rem] overflow-hidden border-line sm:rounded-xl sm:border bg-window shadow-[inset_0_1px_0_var(--window-highlight),0_40px_120px_-40px_var(--window-shadow)]">
        <div className="flex h-11 items-center gap-3 border-b border-line px-4 text-[0.875rem]">
          <LogoMark className="size-4 text-ink-2" />
          <span className="hidden text-ink-3 sm:inline">Household</span>
          <span className="hidden text-ink-3 sm:inline">/</span>
          <span className="hidden text-ink-3 sm:inline">Fixes</span>
          <span className="hidden text-ink-3 sm:inline">/</span>
          <span className="truncate text-ink">Sarah’s meeting ran late</span>
          <span className="ml-auto hidden shrink-0 rounded-lg border border-line p-0.5 text-[0.8125rem] sm:flex">
            {["wegotchu", "Baseline", "Side by side"].map((t) => (
              <span
                key={t}
                className={cn("rounded-md px-2.5 py-1", t === "Side by side" ? "bg-raised text-ink" : "text-ink-3")}
              >
                {t}
              </span>
            ))}
          </span>
        </div>

        <div className="border-b border-line px-5 py-6 sm:px-8">
          <p className="text-[0.8125rem] text-ink-3">The same change, the same model, the same checks</p>
          <h1 className="mt-1.5 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">
            “My meeting is running till 18:30.” Who gets Sophie?
          </h1>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-[minmax(0,1fr)_1px_minmax(0,1fr)]">
          <div className="flex px-5 py-7 sm:px-8">
            <Side
              tone="flat"
              who="cascade"
              title="A family calendar AI"
              sawLabel="What it saw: the calendars as text"
              saw={
                <pre className="num font-mono text-[0.75rem] leading-[1.75] whitespace-pre-wrap text-ink-2">
                  {FLAT.join("\n")}
                </pre>
              }
              answer="William is free from 16:00, so William picks up Sophie."
              rules={BASELINE_RULES}
              verdict="Breaks 1 rule. Ellie misses her appointment."
            />
          </div>
          <div aria-hidden className="hidden bg-line md:block" />
          <div className="flex border-t border-line px-5 py-7 sm:px-8 md:border-t-0">
            <Side
              tone="graph"
              who="coordinator"
              title="wegotchu"
              sawLabel="What it saw: the household graph, and three agents"
              saw={<MiniGraph />}
              answer="Ellie’s clinic moves to 16:30. William drives her, then picks up Sophie at 17:30."
              extra={
                <p className="mt-2.5 flex items-center gap-2 text-[0.8125rem] text-ink-3">
                  <HeartHandshake className="size-3.5" strokeWidth={1.75} />
                  Emma wasn’t asked again. She covered 3 of the last 4.
                </p>
              }
              rules={GRAPH_RULES}
              verdict="Works for everyone. Ellie and William approved."
            />
          </div>
        </div>
      </div>
    </div>
  );
}
