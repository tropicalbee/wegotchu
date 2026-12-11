import type { ReactNode } from "react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

export function Face({ name, className }: { name?: string | null; className?: string }) {
  return <Avatar className={cn("size-8 border border-line-strong", className)}><AvatarFallback className="text-[0.75rem] font-medium bg-raised text-ink-2">{name?.trim().charAt(0) || "?"}</AvatarFallback></Avatar>;
}
export function Bubbles({ from, face, mine, children }: { from?: string | null; face?: ReactNode; mine?: boolean; children: ReactNode }) {
  return <li className={cn("flex items-start gap-2", mine && "justify-end")}>
    {!mine && <span className={cn("shrink-0", from && "mt-[1.3rem]")}>{face}</span>}
    <div className={cn("flex min-w-0 flex-col gap-1", mine ? "items-end" : "items-start")}>
      {from && <span className="px-3 text-[0.75rem] text-ink-3">{from}</span>}{children}
    </div>
  </li>;
}
export function Bubble({ mine, children }: { mine?: boolean; children: ReactNode }) {
  return <p className={cn("max-w-[17rem] rounded-[1.15rem] px-3.5 py-2 text-[0.9375rem] leading-snug", mine ? "bg-ink text-paper" : "bg-raised text-ink")}>{children}</p>;
}
export function AppFace() {
  return <span className="grid size-7 shrink-0 place-items-center rounded-[0.45rem] bg-ink text-paper"><LogoMark className="size-4" /></span>;
}
