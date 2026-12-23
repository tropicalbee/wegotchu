import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Persona } from "../landing/Persona";
import type { StepLine } from "./threadModel";

export function HowWeGotHere({ runId, wide, steps, hidden, pending, thatsRight, overrule }: { runId: string; wide?: boolean; steps: StepLine[]; hidden: Set<string>; pending: Record<string, boolean>; thatsRight: (id: string) => void; overrule: (runId: string, messageId: string) => unknown }) {
  const [toggled, setOpen] = useState(false);
  const open = wide || toggled;
  if (!steps.length) return null;
  const people = [...new Set(steps.filter((step) => step.kind !== "fairness").map((step) => step.person_id).filter((id): id is string => Boolean(id)))].slice(0, 3);
  return <div className={wide ? "rounded-2xl border border-line px-5 py-4" : "mt-2.5"}>
    {wide ? <p className="text-caption text-ink-3">How we got here</p> : <button type="button" aria-expanded={open} onClick={() => setOpen((value) => !value)} className="flex h-control-sm items-center gap-2 rounded-full border border-line pr-3 pl-1.5 text-caption text-ink-2 transition-colors hover:bg-raised hover:text-ink active:bg-raised disabled:pointer-events-none disabled:opacity-40 relative after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']">
      <span className="flex -space-x-1">{people.map((who) => <span key={who} className="grid size-6 place-items-center rounded-full border border-line-strong bg-raised"><Persona who="agent" className="size-3.5" /></span>)}</span>
      How we got here<ChevronDown className={cn("size-3.5 transition-transform motion-reduce:transition-none", open && "rotate-180")} strokeWidth={2} />
    </button>}
    {open && <ul className="mt-3 flex flex-col gap-2.5 pl-1">{steps.map((step) => {
      const name = step.kind === "fairness" ? "Fairness" : step.kind === "own" ? "Your agent" : `${step.name ?? (step.person_id ? step.person_id[0].toUpperCase() + step.person_id.slice(1) : "Family")}’s agent`;
      const controls = step.kind === "own" && step.message_id && ["accept", "counter"].includes(step.decision ?? "") && !hidden.has(step.message_id);
      return <li key={step.id} className="flex gap-2.5"><Persona who={step.kind === "fairness" ? "fairness" : "agent"} className="mt-0.5 size-4" /><div className="min-w-0 text-body leading-snug text-ink-2"><span className="font-medium text-ink">{name}</span> {step.text}
        {controls && <span className="mt-2 flex gap-2"><Button variant="outline" disabled={pending[step.message_id!]} onClick={() => thatsRight(step.message_id!)} className="h-control-sm rounded-full border-line-strong bg-transparent px-3 text-caption active:bg-raised">That’s right</Button><Button variant="outline" disabled={pending[step.message_id!]} onClick={() => void overrule(runId, step.message_id!)} className="h-control-sm rounded-full border-line-strong bg-transparent px-3 text-caption active:bg-raised">{pending[step.message_id!] ? "Asking..." : "Not this time"}</Button></span>}
      </div></li>;
    })}</ul>}
  </div>;
}
