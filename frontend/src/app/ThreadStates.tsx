import { Button } from "@/components/ui/button";
import { Skeleton as Bone } from "@/components/ui/skeleton";

export function Skeleton() {
  return <li role="status" aria-busy="true" aria-label="Loading family thread" className="flex flex-col gap-6"><Bone className="h-10 w-3/4 rounded-[1.15rem]" /><Bone className="h-24 w-4/5 rounded-2xl" /></li>;
}
export function EmptyThread() {
  return <li className="text-center text-body text-ink-3"><p>Tell the family what changed</p><p>Start with @wegotchu to get a fix.</p></li>;
}
export function ErrorState({ message, retry }: { message: string; retry: () => unknown }) {
  return <li role="alert" className="text-body text-ink-2"><p>{message || "Can’t reach wegotchu. Check your connection."}</p><Button variant="outline" className="mt-2 rounded-full" onClick={() => void retry()}>Retry</Button></li>;
}
export function OfflineBanner() {
  return <p role="status" className="border-b border-line px-4 py-2 text-caption text-ink-3">You’re offline. Your messages will wait.</p>;
}
export function TypingBubble() {
  return <p aria-label="wegotchu is finding a fix" className="max-w-[17rem] rounded-[1.15rem] bg-raised px-3.5 py-2 text-body leading-snug text-ink"><span className="motion-safe:animate-pulse motion-reduce:animate-none" aria-hidden>···</span></p>;
}
