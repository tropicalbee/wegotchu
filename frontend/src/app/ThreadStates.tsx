import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import api, { type Api, type ServerEvent } from "./api";
import { Skeleton as Bone } from "@/components/ui/skeleton";

export function Skeleton() {
  return <li role="status" aria-busy="true" aria-label="Loading family thread" className="flex flex-col gap-6"><Bone className="h-10 w-3/4 rounded-[1.15rem]" /><Bone className="h-24 w-4/5 rounded-2xl" /></li>;
}
export function EmptyThread() {
  return <li className="text-center text-body text-ink-3"><p>Tell the family what changed</p><p>Start with @wegotchu to get a fix.</p></li>;
}
export function ErrorState({ message, retry }: { message: string; retry?: () => unknown }) {
  return <li role="alert" className="text-body text-ink-2"><p>{message || "Can’t reach wegotchu. Check your connection."}</p>{retry && <Button variant="outline" className="mt-2 rounded-full" onClick={() => void retry()}>Retry</Button>}</li>;
}
export function OfflineBanner() {
  return <p role="status" className="border-b border-line px-4 py-2 text-caption text-ink-3">You’re offline. Your message stays here until you’re back.</p>;
}
const STEPS: Record<string, string> = { match: "Checking what else this touches", hop: "Checking what else this touches", sandbox: "Trying out a plan", plans: "Choosing the fairest one" };
// A message from the coordinator is its own thinking; only an answer from someone counts.
const ANSWERS = ["accept", "reject", "counter"];

/** The words for one stream event; only the kind is read, never a title, a name or what anyone said. */
function stepFor(event: string, data: string): string | undefined {
  if (event !== "message") return STEPS[event];
  try { return ANSWERS.includes(JSON.parse(data).kind) ? "Asking the family" : undefined; } catch { return undefined; }
}

/** wegotchu at work: without a run the message is still on its way, with one the words follow its real steps. */
export function TypingBubble({ client = api, runId }: { client?: Api; runId?: string }) {
  const [step, setStep] = useState("");
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 20_000);
    return () => clearTimeout(timer);
  }, []);
  useEffect(() => {
    if (!runId) return;
    const abort = new AbortController();
    const leave = client.onSessionChange?.(() => abort.abort());
    const hear = ({ event, data }: ServerEvent) => {
      // A finished stream would be reopened and replayed for ever.
      if (event === "done" || event === "error") { abort.abort(); return; }
      const next = stepFor(event, data);
      if (next) setStep(next);
    };
    new Promise((resolve) => resolve(client.stream(`/runs/${encodeURIComponent(runId)}/stream`, hear, abort.signal))).catch(() => undefined);
    return () => { abort.abort(); leave?.(); };
  }, [client, runId]);
  return <div role="status" aria-atomic="false" aria-label="wegotchu is finding a fix" className="max-w-[17rem] rounded-[1.15rem] bg-raised px-3.5 py-2 text-body leading-snug">
    {/* The guard keeps the words solid where the gradient cannot be drawn. */}
    <p className="text-ink-3 supports-[color:color-mix(in_oklch,red,blue)]:shimmer supports-[color:color-mix(in_oklch,red,blue)]:shimmer-color-ink">{step || (runId ? "Looking for a fix" : "Reading your message")}</p>
    {slow && <p className="mt-1 text-caption text-ink-3">Still working. Some AI models take a little longer.</p>}
  </div>;
}
