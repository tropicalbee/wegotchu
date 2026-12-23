import { useEffect, useRef, useState } from "react";
import { Check, CornerDownRight, Lock, Search, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { TypeLine } from "./LiveRun";
import { Heading } from "./Sections";
import { Persona } from "./Persona";

const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Steps a card through 0..last. "view" plays once when the card first scrolls into view;
 * "hover" replays on a loop only while the pointer is over the card. At rest, and under reduced
 * motion, the card shows its finished state.
 */
export function useCycle<T extends HTMLElement>(last: number, mode: "view" | "hover", stepMs = 700, holdMs = 2400) {
  const ref = useRef<T>(null);
  const [step, setStep] = useState(last);
  const [active, setActive] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node || reducedMotion()) return;
    if (mode === "hover") {
      const enter = () => setActive(true);
      const leave = () => setActive(false);
      node.addEventListener("pointerenter", enter);
      node.addEventListener("pointerleave", leave);
      return () => {
        node.removeEventListener("pointerenter", enter);
        node.removeEventListener("pointerleave", leave);
      };
    }
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setActive(true);
          observer.disconnect();
        }
      },
      { threshold: 0.45 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [mode]);

  useEffect(() => {
    setStep(active ? 0 : last);
  }, [active, last]);

  useEffect(() => {
    if (!active) return;
    if (step >= last && mode === "view") {
      setActive(false);
      return;
    }
    const timer = window.setTimeout(() => setStep((s) => (s >= last ? 0 : s + 1)), step >= last ? holdMs : stepMs);
    return () => window.clearTimeout(timer);
  }, [step, active, last, mode, stepMs, holdMs]);

  return { ref, step };
}

const on = (step: number, at: number) => (step >= at ? "true" : "false");

const SENTENCE = "@wegotchu Sarah's meeting runs till 18:30";

/** Notice: the sentence types in, the calendar search runs, the real event is picked out. */
function Notice({ step }: { step: number }) {
  const options = [
    { title: "Weekly sync", note: "Sarah, Office, 15:00 to 17:00", match: true },
    { title: "Clinic appointment", note: "Ellie, Clinic, 17:00 to 18:00" },
    { title: "Gym", note: "Emma, Gym, 17:00 to 18:00" },
    { title: "School ends", note: "Sophie, School, 17:30" },
  ];
  const matched = step >= 3;
  return (
    <div className="absolute inset-x-6 top-8">
      <div className="flex h-12 items-center gap-2.5 rounded-xl border border-line-strong bg-raised px-4 text-[0.9375rem] text-ink shadow-[0_20px_50px_-20px_rgba(0,0,0,0.9)]">
        <Search className="size-4 shrink-0 text-ink-3" strokeWidth={1.75} />
        <span className="truncate">{step >= 1 && <TypeLine text={SENTENCE} typing={step === 1} />}</span>
      </div>
      <div data-shown={on(step, 2)} className="beat mt-2 overflow-hidden rounded-xl border border-line bg-pane">
        {options.map((o) => (
          <div
            key={o.title}
            className={cn(
              "edge flex items-center gap-3 px-4 py-3",
              o.match && matched ? "bg-raised" : matched ? "opacity-45" : "",
            )}
          >
            <CornerDownRight
              className={cn("size-4 shrink-0", o.match && matched ? "text-ink-2" : "text-transparent")}
            />
            <div className="min-w-0">
              <p className={cn("text-[0.875rem]", o.match && matched ? "text-ink" : "text-ink-2")}>{o.title}</p>
              <p className="num truncate text-[0.8125rem] text-ink-3">{o.note}</p>
            </div>
            {o.match && matched && <span className="ml-auto text-[0.8125rem] text-ink-3">match</span>}
          </div>
        ))}
      </div>
    </div>
  );
}

/** Trace: the disruption spreads along the graph, one hop at a time. */
function Trace({ step }: { step: number }) {
  const node =
    "beat absolute w-[64%] rounded-xl border bg-pane px-4 py-3 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.9)] sm:w-[29%]";
  return (
    <div className="absolute inset-0">
      <svg viewBox="0 0 100 360" preserveAspectRatio="none" className="absolute inset-0 hidden h-full w-full sm:block" aria-hidden>
        <path
          d="M 32 80 C 35 80, 34 172, 37 172"
          fill="none"
          stroke="var(--ink-2)"
          strokeWidth="1.5"
          strokeDasharray="5 5"
          vectorEffect="non-scaling-stroke"
          className="edge"
          opacity={step >= 2 ? 1 : 0}
        />
        <path
          d="M 66 172 C 69 172, 68 264, 71 264"
          fill="none"
          stroke="var(--line-strong)"
          strokeWidth="1.5"
          vectorEffect="non-scaling-stroke"
          className="edge"
          opacity={step >= 3 ? 1 : 0}
        />
      </svg>
      <div data-shown={on(step, 1)} className={cn(node, "top-8 left-[4%] border-line-strong sm:top-12 sm:left-[3%]")}>
        <p className="text-[0.875rem] text-ink">Weekly sync</p>
        <p className="num text-[0.8125rem] text-ink-3">Sarah, now ends 18:30</p>
      </div>
      <div
        data-shown={on(step, 2)}
        className={cn(node, "top-[7.5rem] left-[18%] border-dashed border-ink-2 sm:top-[8.75rem] sm:left-[37%]")}
      >
        <div className="flex items-center justify-between gap-2">
          <p className="truncate text-[0.875rem] text-ink">Sophie's pickup</p>
          <Badge variant="outline" className="border-dashed border-ink-2 text-ink">
            Broken
          </Badge>
        </div>
        <p className="num truncate text-[0.8125rem] text-ink-3">17:30, no driver</p>
      </div>
      <div data-shown={on(step, 3)} className={cn(node, "top-[13rem] left-[32%] border-line sm:top-[14.5rem] sm:left-[71%]")}>
        <div className="flex items-center justify-between gap-2">
          <p className="truncate text-[0.875rem] text-ink">Ellie's clinic</p>
          <Badge variant="outline" className="border-line-strong text-ink-2">
            Hop 2
          </Badge>
        </div>
        <p className="num truncate text-[0.8125rem] text-ink-3">No ride if William covers</p>
      </div>
    </div>
  );
}

/** Ask: the agents answer one by one; the reason behind Ellie's yes stays in her store. */
function Ask({ step }: { step: number }) {
  return (
    <div className="absolute inset-x-6 top-8 flex flex-col gap-2.5">
      <div data-shown={on(step, 1)} className="beat rounded-xl border border-line bg-pane px-4 py-3 opacity-60">
        <div className="flex items-center gap-2.5">
          <Persona who="emma" className="size-7 opacity-70" />
          <p className="text-[0.875rem] text-ink-2">Emma's agent: I can, but it's my 4th in a row.</p>
        </div>
      </div>
      <div data-shown={on(step, 2)} className="beat rounded-xl border border-line bg-pane px-4 py-3 opacity-80">
        <div className="flex items-center gap-2.5">
          <Persona who="william" className="size-7" />
          <p className="text-[0.875rem] text-ink-2">William's agent: only if Ellie's clinic moves.</p>
        </div>
      </div>
      <div
        data-shown={on(step, 3)}
        className="beat rounded-xl border border-line-strong bg-raised px-4 py-3 shadow-[0_20px_50px_-20px_rgba(0,0,0,0.9)]"
      >
        <div className="flex items-center gap-2.5">
          <Persona who="ellie" className="size-7" />
          <p className="text-[0.9375rem] text-ink">Ellie's agent: counter, 16:30 works.</p>
        </div>
        <p
          data-shown={on(step, 4)}
          className="beat mt-2 flex items-center gap-1.5 pl-[2.375rem] text-[0.8125rem] text-ink-3"
        >
          <Lock className="size-3.5" strokeWidth={1.75} />
          Why it works stays in Ellie's store
        </p>
      </div>
    </div>
  );
}

/** Fix: each plan runs in a throwaway copy of the graph; two fail, one passes every rule. */
function Fix({ step }: { step: number }) {
  const copy =
    "beat absolute w-[80%] rounded-xl border bg-pane p-4 shadow-[0_24px_60px_-24px_rgba(0,0,0,0.95)] sm:top-10 sm:w-[30%]";
  const rules = ["No double booking", "No child alone", "Fixed plans stay", "Every ride has a driver"];
  return (
    <div className="absolute inset-0">
      <div data-shown={on(step, 1)} className={cn(copy, "top-5 left-[4%] border-line sm:left-[3%]")}>
        <p className="text-[0.8125rem] text-ink-3">Sandbox copy 1</p>
        <p className="mt-1 text-[0.9375rem] text-ink-3">William takes the pickup</p>
        <p data-shown={on(step, 2)} className="beat mt-3 flex items-center gap-2 text-[0.8125rem] text-ink-2">
          <X className="size-4" strokeWidth={2} /> Ellie left without a ride
        </p>
      </div>
      <div data-shown={on(step, 3)} className={cn(copy, "top-[4.25rem] left-[10%] border-line sm:left-[35%]")}>
        <p className="text-[0.8125rem] text-ink-3">Sandbox copy 2</p>
        <p className="mt-1 text-[0.9375rem] text-ink-3">Emma takes the pickup</p>
        <p data-shown={on(step, 4)} className="beat mt-3 flex items-center gap-2 text-[0.8125rem] text-ink-2">
          <X className="size-4" strokeWidth={2} /> Unfair: her 4th cover in a row
        </p>
      </div>
      <div
        data-shown={on(step, 5)}
        className={cn(
          copy,
          "top-[7.5rem] left-[16%] bg-raised sm:top-6 sm:left-[67%]",
          step >= 10 ? "border-[var(--fix-edge)]" : "border-line-strong",
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <p className="text-[0.8125rem] text-ink-3">Sandbox copy 3</p>
          <Badge
            data-shown={on(step, 10)}
            variant="outline"
            className="beat border-transparent bg-fix-soft text-fix-ink"
          >
            <Check strokeWidth={2.5} /> Passes
          </Badge>
        </div>
        <p className="mt-1 text-[0.9375rem] text-ink">Clinic to 16:30, William drives both</p>
        <ul className="mt-3 flex flex-col gap-1.5 text-[0.8125rem] text-ink-2">
          {rules.map((r, i) => (
            <li key={r} data-shown={on(step, 6 + i)} className="beat flex items-center gap-1.5">
              <Check className="size-3.5 shrink-0 text-fix" strokeWidth={2.5} />
              {r}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function Step({
  title,
  body,
  wide,
  last,
  mode = "hover",
  stepMs,
  Visual,
}: {
  title: string;
  body: string;
  wide?: boolean;
  last: number;
  mode?: "view" | "hover";
  stepMs?: number;
  Visual: (props: { step: number }) => React.ReactElement;
}) {
  const { ref, step } = useCycle<HTMLElement>(last, mode, stepMs);
  return (
    <article
      ref={ref}
      className={cn(
        "relative flex h-[30rem] flex-col justify-end overflow-hidden rounded-2xl border border-line bg-window",
        wide && "lg:col-span-2",
      )}
    >
      <div
        aria-hidden
        className="absolute inset-x-0 top-0 bottom-24 overflow-hidden [mask-image:linear-gradient(to_bottom,#000_70%,transparent)]"
      >
        <Visual step={step} />
      </div>
      <p className="relative max-w-[46ch] px-6 pb-6 text-[0.9375rem] leading-relaxed text-ink-3">
        <span className="font-medium text-ink">{title}</span> {body}
      </p>
    </article>
  );
}

export function HowItWorks() {
  return (
    <section id="how" aria-labelledby="how-title" className="scroll-mt-20 pt-28 pb-24">
      <Heading id="how-title" title="How a broken day gets fixed." rest="Four steps, each one in the household graph, so every step can be checked." />

      <div className="mt-14 grid grid-cols-1 gap-3 lg:grid-cols-3">
        <Step
          wide
          mode="view"
          title="Trace."
          body="It follows who drives whom and who waits for whom, so it sees the second thing that breaks, not just the first."
          last={3}
          stepMs={900}
          Visual={Trace}
        />
        <Step
          title="Notice."
          body="Tell @wegotchu what changed, in plain words. It finds the real event in the family's calendars."
          last={3}
          stepMs={1100}
          Visual={Notice}
        />
        <Step
          title="Ask."
          body="Every adult has an agent that answers for them and keeps their reasons private."
          last={4}
          stepMs={900}
          Visual={Ask}
        />
        <Step
          wide
          title="Fix."
          body="Each plan is tried in a throwaway copy of the household first. Only the one that breaks nothing, and is fair, comes back to you."
          last={10}
          stepMs={500}
          Visual={Fix}
        />
      </div>
    </section>
  );
}
