import { cn } from "@/lib/utils";

/** Minutes east of UTC in `zone` at this moment. */
function offsetOf(zone: string, at: Date): number {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric" }).formatToParts(at);
  const part = (type: string) => Number(parts.find((each) => each.type === type)?.value);
  return Math.round((Date.UTC(part("year"), part("month") - 1, part("day"), part("hour"), part("minute")) - Math.floor(at.getTime() / 60000) * 60000) / 60000);
}

/** Said when this device's clock differs from the family's; null when they agree or the zone is unknown. */
export function familyTimeLine(zone: string | null | undefined, now = new Date(), device = -now.getTimezoneOffset()): string | null {
  if (!zone) return null;
  try {
    if (offsetOf(zone, now) === device) return null;
  } catch {
    return null;
  }
  return `Times are in your family's time (${zone.split("/").pop()!.replace(/_/g, " ")}).`;
}

export function FamilyTime({ zone, className }: { zone?: string | null; className?: string }) {
  const line = familyTimeLine(zone);
  return line ? <p className={cn("text-caption text-ink-3", className)}>{line}</p> : null;
}
