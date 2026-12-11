import { HeartHandshake, Lock, Route } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";

// Design state: Ellie opening the invite link Sarah sent her.

const FAMILY = ["Sarah", "William", "Sophie", "Emma"];

const POINTS = [
  { icon: Route, text: "When a plan breaks, wegotchu finds a fix and asks you before anything changes." },
  { icon: Lock, text: "Your agent keeps what you tell it private. Others only see yes, no or a counter." },
  { icon: HeartHandshake, text: "It keeps track of who covered last, so it doesn’t always land on you." },
];

export function Join() {
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper px-5 sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center justify-center pt-[env(safe-area-inset-top)]">
        <LogoMark className="size-[1.375rem] text-ink" />
      </header>

      <main className="flex min-h-0 flex-1 flex-col overflow-y-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <span aria-hidden className="mt-10 flex justify-center -space-x-2">
          {FAMILY.map((name) => (
            <Avatar key={name} className="size-11 border border-line-strong ring-[3px] ring-paper">
              <AvatarFallback className="bg-raised text-[0.9375rem] font-medium text-ink-2">{name[0]}</AvatarFallback>
            </Avatar>
          ))}
        </span>

        <h1 className="mt-6 text-center text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">
          Sarah invited you to Our family
        </h1>
        <p className="mt-2 text-center text-[0.9375rem] text-ink-2">Join as Ellie to plan pickups, rides and appointments together.</p>

        <ul className="mt-9 flex flex-col gap-4">
          {POINTS.map(({ icon: Icon, text }) => (
            <li key={text} className="flex gap-3">
              <Icon className="mt-0.5 size-[1.125rem] shrink-0 text-ink-3" strokeWidth={1.75} />
              <p className="text-[0.9375rem] text-ink-2">{text}</p>
            </li>
          ))}
        </ul>
      </main>

      <footer className="shrink-0 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Join as Ellie</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">Not Ellie? Ask Sarah for your own link.</p>
      </footer>
    </div>
  );
}
