import { Check, ChevronLeft, Copy, Share } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Sarah on step 3. William has joined, Ellie's link is copied, Emma's is not sent yet.

type Invitee = { name: string; state: "joined" | "copied" | "new" };

const INVITEES: Invitee[] = [
  { name: "William", state: "joined" },
  { name: "Ellie", state: "copied" },
  { name: "Emma", state: "new" },
];

function Face({ name, joined }: { name: string; joined?: boolean }) {
  return (
    <Avatar className="size-10 border border-line-strong">
      <AvatarFallback
        className={cn("text-[0.875rem] font-medium", joined ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

export function Invites() {
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto size-[1.375rem] text-ink" />
        <span className="num w-10 text-right text-[0.8125rem] text-ink-3">3 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Invite your family</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">
          Send each person their own link. It works once, for 24 hours, and sets up their agent.
        </p>

        <ul className="mt-7 divide-y divide-line border-y border-line">
          {INVITEES.map((p) => (
            <li key={p.name} className="flex items-center gap-3 py-3">
              <Face name={p.name} joined={p.state === "joined"} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] font-medium text-ink">{p.name}</span>
                <span className={cn("block text-[0.8125rem]", p.state === "joined" ? "text-fix-ink" : "text-ink-3")}>
                  {p.state === "joined" ? "Joined" : p.state === "copied" ? "Link copied, not joined yet" : "Not sent yet"}
                </span>
              </span>
              {p.state === "joined" ? (
                <Check className="size-4 text-fix" strokeWidth={2.5} aria-label="Joined" />
              ) : (
                <span className="flex gap-1.5">
                  <Button
                    variant="outline"
                    size="icon"
                    aria-label={`Copy ${p.name}’s link`}
                    className="size-9 rounded-full border-line-strong bg-transparent text-ink-2 hover:text-ink active:bg-raised"
                  >
                    <Copy className="size-4" strokeWidth={1.75} />
                  </Button>
                  <Button
                    variant="outline"
                    className="h-9 rounded-full border-line-strong bg-transparent px-3.5 text-[0.875rem] text-ink active:bg-raised"
                  >
                    <Share className="size-4" strokeWidth={1.75} />
                    Send
                  </Button>
                </span>
              )}
            </li>
          ))}
        </ul>

        <p className="mt-4 text-[0.8125rem] text-ink-3">Sophie is 8, so she has no phone or agent. She’s still in every plan.</p>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Open the family thread</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">Next, connect your own calendar.</p>
      </footer>
    </div>
  );
}
