import { cn } from "@/lib/utils";
import { reachLine } from "./reach";

/** Under a button that makes a link, when the link cannot leave home. */
export function ReachNote({ className }: { className?: string }) {
  const line = reachLine(window.location.hostname);
  return line ? <p className={cn("mt-2 text-caption text-ink-3", className)}>{line}</p> : null;
}
