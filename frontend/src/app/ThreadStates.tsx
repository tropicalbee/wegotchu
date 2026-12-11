import { Button } from "@/components/ui/button";

export function Skeleton() {
  return <li aria-label="Loading family thread" className="flex flex-col gap-6 motion-safe:animate-pulse"><span className="h-10 w-3/4 rounded-[1.15rem] bg-raised" /><span className="h-24 w-4/5 rounded-2xl bg-raised" /></li>;
}
export function EmptyThread() {
  return <li className="text-center text-[0.9375rem] text-ink-3">Tell the family what changed</li>;
}
export function ErrorState({ message, retry }: { message: string; retry: () => unknown }) {
  return <li role="alert" className="text-[0.875rem] text-ink-2"><p>{message || "Can’t reach wegotchu. Check your connection."}</p><Button variant="outline" className="mt-2 rounded-full" onClick={() => void retry()}>Retry</Button></li>;
}
export function OfflineBanner() {
  return <p role="status" className="border-b border-line px-4 py-2 text-[0.8125rem] text-ink-3">You’re offline. Your messages will wait.</p>;
}
export function TypingBubble() {
  return <p aria-label="wegotchu is finding a fix" className="max-w-[17rem] rounded-[1.15rem] bg-raised px-3.5 py-2 text-[0.9375rem] leading-snug text-ink"><span className="motion-safe:animate-pulse motion-reduce:animate-none" aria-hidden>···</span></p>;
}
