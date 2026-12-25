import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Copy, KeyRound, Lock } from "lucide-react";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { COPY_FAILED, copyText } from "../app/copy";

export function Divider() {
  return (
    <div
      aria-hidden
      className="h-px w-full bg-[linear-gradient(90deg,transparent,var(--line-strong)_20%,var(--line-strong)_80%,transparent)]"
    />
  );
}

/** Linear-style heading: a statement in ink, its continuation in grey. */
export function Heading({ id, title, rest }: { id: string; title: string; rest: string }) {
  return (
    <h2
      id={id}
      className="max-w-[30ch] text-[clamp(1.75rem,3vw,2.625rem)] leading-[1.12] font-semibold tracking-[-0.03em] text-ink"
    >
      {title} <span className="text-ink-3">{rest}</span>
    </h2>
  );
}

const SECRET = "The clinic can move to 16:30. Mornings tire her.";
// What graph/vault.py writes: the wgs1: prefix and a Fernet token (this one is illustrative).
const SEALED = "wgs1:gAAAAABnX2k9Qm8vR3dfT0V4cnF1Z1lKd2xDc0ZrUUhVb0F0SmpYbE5yd2F6R0FfV2h";
const GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=";

/** Scrambles from the sealed token to the plain note while `open`, and back when it closes. */
function Unseal({ open }: { open: boolean }) {
  const [text, setText] = useState(SEALED);
  const frame = useRef(0);
  useEffect(() => {
    const target = open ? SECRET : SEALED;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setText(target);
      return;
    }
    const start = performance.now();
    const tick = (now: number) => {
      const done = Math.min(1, (now - start) / 700);
      const keep = Math.floor(target.length * done);
      let out = target.slice(0, keep);
      for (let i = keep; i < target.length; i++) out += GLYPHS[(i * 7 + Math.floor(now / 40)) % GLYPHS.length];
      setText(out);
      if (done < 1) frame.current = requestAnimationFrame(tick);
    };
    frame.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame.current);
  }, [open]);
  return <>{text}</>;
}

/** One private note, three views: the file on disk, Ellie's agent, and the coordinator. */
export function Privacy() {
  const [open, setOpen] = useState(false);
  const view = "flex flex-col gap-3 p-6";
  return (
    <section id="privacy" aria-labelledby="privacy-title" className="scroll-mt-20 pt-16 pb-24">
      <Heading
        id="privacy-title"
        title="Private by design."
        rest="One note from Ellie, as three different readers see it."
      />

      <div
        data-ui
        onPointerEnter={() => setOpen(true)}
        onPointerLeave={() => setOpen(false)}
        className="mt-12 grid grid-cols-1 overflow-hidden rounded-2xl border border-line bg-window md:grid-cols-3"
      >
        <div className={view}>
          <div className="flex items-center justify-between">
            <span className="text-[0.875rem] text-ink">On disk</span>
            <span className="font-mono text-[0.75rem] text-ink-3">private/ellie/graph.json</span>
          </div>
          <pre className="min-h-[7.5rem] font-mono text-[0.8125rem] leading-[1.7] break-all whitespace-pre-wrap text-ink-3">
            {`"private_text": "${SEALED}"`}
          </pre>
          <p className="mt-auto flex items-center gap-1.5 text-[0.8125rem] text-ink-3">
            <Lock className="size-3.5" strokeWidth={1.75} />
            A copied folder shows only this.
          </p>
        </div>

        <div className={cn(view, "border-t border-line md:border-t-0 md:border-l")}>
          <div className="flex items-center justify-between">
            <span className="text-[0.875rem] text-ink">Ellie's agent</span>
            <span className="flex items-center gap-1.5 font-mono text-[0.75rem] text-fix-ink">
              <KeyRound className="size-3.5" strokeWidth={1.75} />
              keys/ellie.key
            </span>
          </div>
          <pre
            className={cn(
              "min-h-[7.5rem] font-mono text-[0.8125rem] leading-[1.7] break-all whitespace-pre-wrap",
              open ? "text-ink" : "text-ink-3",
            )}
          >
            <Unseal open={open} />
          </pre>
          <p className="mt-auto text-[0.8125rem] text-ink-3">
            {open ? "Unsealed on read, only inside her agent." : "Hover to unseal it with her key."}
          </p>
        </div>

        <div className={cn(view, "border-t border-line md:border-t-0 md:border-l")}>
          <div className="flex items-center justify-between">
            <span className="text-[0.875rem] text-ink">The coordinator</span>
            <span className="font-mono text-[0.75rem] text-ink-3">household graph</span>
          </div>
          <div className="min-h-[7.5rem] font-mono text-[0.8125rem] leading-[1.7]">
            <p className="text-ink-3">ask(ellie)</p>
            <p className="text-ink">COUNTER 16:30</p>
            <p className="mt-2 text-ink-3">// no key, no reason, no note</p>
          </div>
          <p className="mt-auto text-[0.8125rem] text-ink-3">Even the answer is checked so it can't repeat the note.</p>
        </div>
      </div>
    </section>
  );
}

const COMMANDS = [
  {
    tab: "Set up",
    lines: [
      "git clone https://github.com/tropicalbee/wegotchu.git && cd wegotchu",
      "python3 tasks.py setup",
      "cd frontend && npm install && cd ..",
    ],
  },
  { tab: "Start the backend", lines: ["backend/.venv/bin/python tasks.py demo"] },
  { tab: "Start the web app", lines: ["cd frontend && npm run dev"] },
  { tab: "Your Claude (MCP)", lines: ["relate serve --mcp stdio --database relate-data/household --read-only=live"] },
  {
    tab: "CLI query",
    lines: [
      'relate query "MATCH (p:Person)-[c:COVERED_FOR]->() RETURN p.name, count(c)" --database relate-data/household',
    ],
  },
];

/** A docs-style bash block: tabs, prompts, and a copy button that copies the commands only. */
export function RunIt() {
  const [tab, setTab] = useState(0);
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const current = COMMANDS[tab];

  const copy = async () => {
    const done = await copyText(current.lines.join("\n"));
    setCopied(done);
    setFailed(!done);
    if (done) window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <section id="run-it" aria-labelledby="run-title-2" className="scroll-mt-20 pt-16 pb-24">
      <Heading
        id="run-title-2"
        title="Run it on your computer."
        rest="No accounts, no API keys. Set up once, then use two terminals."
      />
      <div className="mt-12 max-w-[56rem] overflow-hidden rounded-xl border border-line bg-window">
        <div className="flex items-center justify-between gap-2 border-b border-line pr-2 pl-1">
          <div role="tablist" aria-label="Commands" className="flex flex-wrap">
            {COMMANDS.map((c, i) => (
              <button
                key={c.tab}
                type="button"
                role="tab"
                aria-selected={i === tab}
                onClick={() => {
                  setTab(i);
                  setCopied(false);
                  setFailed(false);
                }}
                className={cn(
                  "relative h-11 px-3 text-[0.8125rem] transition-colors",
                  i === tab ? "text-ink" : "text-ink-3 hover:text-ink-2",
                )}
              >
                {c.tab}
                {i === tab && <span className="absolute inset-x-3 bottom-0 h-px bg-ink" />}
              </button>
            ))}
          </div>
          <span className="hidden font-mono text-[0.75rem] text-ink-3 sm:block">bash</span>
        </div>
        <div className="flex items-start gap-3 p-4">
          <pre className="min-w-0 flex-1 overflow-x-auto font-mono text-[0.875rem] leading-[1.8] text-ink">
            {current.lines.map((l) => (
              <span key={l} className="block whitespace-pre">
                <span className="text-ink-3 select-none">$ </span>
                {l}
              </span>
            ))}
          </pre>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={copy}
            aria-label={copied ? "Copied" : "Copy commands"}
            className="size-9 shrink-0 rounded-lg text-ink-3 hover:text-ink"
          >
            {copied ? <Check className="text-fix" /> : <Copy />}
          </Button>
        </div>
        {failed && <p role="alert" className="px-4 pb-3 text-[0.875rem] text-ink-2">{COPY_FAILED}</p>}
      </div>
      <p className="mt-4 text-[0.875rem] text-ink-3">
        These are for macOS and Linux; the README has the Windows ones. Live agents are optional: set LLM_PROVIDER to nvidia, groq or gemini and add your key in .env, then start the backend with tasks.py demo LIVE=1.
      </p>
    </section>
  );
}

export function Faq() {
  const items = [
    {
      q: "Do I need an API key?",
      a: "No. The demo runs on a built-in mock model. For live agents, set LLM_PROVIDER to nvidia, groq or gemini and add your own key in .env, then start the backend with tasks.py demo LIVE=1. Without LIVE=1 it stays on the mock model.",
    },
    {
      q: "Does it message anyone for me?",
      a: "No. It never sends messages or emails. Each person approves a plan in the app before anything changes.",
    },
    {
      q: "What does it store?",
      a: "The household graph in relate-data/household, one sealed store per adult, and hashed member tokens. Imported calendars stay in a git-ignored folder.",
    },
    {
      q: "Can I use my own calendar?",
      a: "Yes. Import an .ics file. An agent proposes the links (who drives whom, where it is) and you confirm them before they join the graph.",
    },
  ];
  return (
    <section id="faq" aria-labelledby="faq-title" className="scroll-mt-20 pt-16 pb-24">
      <div className="grid grid-cols-1 gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <Heading id="faq-title" title="Questions." rest="The short answers. The README has the long ones." />
        <Accordion type="single" collapsible className="border-t border-line">
          {items.map((it) => (
            <AccordionItem key={it.q} value={it.q} className="border-line">
              <AccordionTrigger className="py-5 text-[1rem] text-ink hover:no-underline">{it.q}</AccordionTrigger>
              <AccordionContent className="pb-5 text-[0.9375rem] leading-relaxed text-ink-2">{it.a}</AccordionContent>
            </AccordionItem>
          ))}
        </Accordion>
      </div>
    </section>
  );
}

/** The close: the five agents as art, one line, one quiet link. */
export function Closing() {
  return (
    <>
      <section aria-labelledby="close-title" className="flex flex-col items-center pt-20 pb-24 text-center">
        <div
          role="img"
          aria-label="The five wegotchu agents: the coordinator, your agent, Sophie&apos;s advocate, the tester and the fairness keeper."
          className="flex items-end justify-center gap-6 sm:gap-10"
        >
          {["coordinator", "your-agent", "sophies-advocate", "tester", "fairness"].map((f, i) => (
            <img
              key={f}
              src={`/assets/${f}.svg`}
              alt=""
              width={86}
              height={80}
              style={{ animationDelay: `${i * 180}ms` }}
              className="persona-bob h-auto w-14 [image-rendering:pixelated] sm:w-[5.5rem]"
            />
          ))}
        </div>
        <h2
          id="close-title"
          className="mt-12 max-w-[20ch] text-[clamp(2rem,3.6vw,3rem)] leading-[1.08] font-semibold tracking-[-0.035em] text-ink"
        >
          One disruption. <span className="text-ink-3">Nobody's problem.</span>
        </h2>
        <a
          href="/app"
          className="mt-8 inline-flex h-10 items-center gap-1.5 rounded-full px-2 text-[0.9375rem] text-ink-2 transition-colors hover:text-ink"
        >
          Open the household
          <ArrowRight className="size-4" strokeWidth={1.75} />
        </a>
      </section>
      <footer className="grid grid-cols-1 gap-3 border-t border-line py-8 text-[0.8125rem] text-ink-3 md:grid-cols-[1fr_auto_1fr]">
        <span>wegotchu, by tropicalbee. Apache-2.0.</span>
        <span>Built on Relate. Type: Geist. Components: shadcn/ui.</span>
        <span className="md:text-right">Inspired by Linear, Vercel and relatedb.ai.</span>
      </footer>
    </>
  );
}
