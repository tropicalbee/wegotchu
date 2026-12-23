import { Check, ChevronLeft, Copy, Share } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { navigate } from "./navigation";
import { useInvites } from "./useInvites";
import { OnboardingState, FieldError } from "./OnboardingState";
import { COPY_FAILED } from "./copy";
import { ReachNote } from "./ReachNote";

// Design state: Sarah on step 3. William has joined, Ellie's link is copied, Emma's is not sent yet.

function Face({ name, joined }: { name: string; joined?: boolean }) {
  return (
    <Avatar className="size-10 border border-line-strong">
      <AvatarFallback
        className={cn("text-body font-medium", joined ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

export function Invites({ client = api }: { client?: Api }) {
  const state = useInvites(client);
  const invitees = (state.data?.people ?? []).filter((p) => p.has_agent && p.person_id !== state.data?.me.person_id).map((p) => ({ ...p, state: p.joined ? "joined" : state.copied[p.person_id] ? "copied" : "new" }));
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          onClick={() => navigate("/app/places")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto h-7 text-ink" />
        <span className="num w-10 text-right text-caption text-ink-3">3 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">Invite your family</h1>
        <p className="mt-2 text-body text-ink-2">
          Send each person their own link. It works once, for 24 hours, and sets up their agent.
        </p>

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />
        <ul className="mt-7 divide-y divide-line border-y border-line">
          {invitees.map((p) => (
            <li key={p.person_id} className="flex items-center gap-3 py-3">
              <Face name={p.name} joined={p.state === "joined"} />
              <span className="min-w-0 flex-1">
                <span className="block text-body font-medium text-ink">{p.name}</span>
                {p.role && <span className="block text-caption text-ink-3">{p.role}</span>}
                <span className={cn("block text-caption", p.state === "joined" ? "text-fix-ink" : "text-ink-3")}>
                  {p.state === "joined" ? "Joined" : p.state === "copied" ? "Link copied, not joined yet" : "Not sent yet"}
                </span>
                <FieldError message={state.errors[p.person_id]} />
                {state.links[p.person_id] && <span role="alert" className="block text-caption text-ink-2">{COPY_FAILED}</span>}
                {state.links[p.person_id] && <span className="block select-all break-all text-caption text-ink-3">{state.links[p.person_id]}</span>}
              </span>
              {p.state === "joined" ? (
                <Check className="size-4 text-fix" strokeWidth={2.5} aria-label="Joined" />
              ) : (
                <span className="flex gap-1.5">
                  <Button
                    variant="outline"
                    size="icon"
                    aria-label={`Copy ${p.name}’s link`}
                    disabled={state.pending[p.person_id]}
                    onClick={() => void state.send(p.person_id, false)}
                    className="size-9 rounded-full border-line-strong bg-transparent text-ink-2 hover:text-ink active:bg-raised"
                  >
                    <Copy className="size-4" strokeWidth={1.75} />
                  </Button>
                  <Button
                    variant="outline"
                    disabled={state.pending[p.person_id]}
                    onClick={() => void state.send(p.person_id, true)}
                    className="h-control-sm rounded-full border-line-strong bg-transparent px-3.5 text-caption text-ink active:bg-raised"
                  >
                    <Share className="size-4" strokeWidth={1.75} />
                    {state.pending[p.person_id] ? "Sending..." : "Send"}
                  </Button>
                </span>
              )}
            </li>
          ))}
        </ul>
        <ReachNote />

        {(state.data?.people ?? []).filter((p) => !p.has_agent).map((p) => <p key={p.person_id} className="mt-4 text-caption text-ink-3">{p.name} has no phone or agent. They are still in every plan.</p>)}
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button onClick={() => navigate("/app/calendar")} className="h-control w-full rounded-full text-body active:opacity-85">Add your calendar</Button>
        <p className="mt-2.5 text-center text-caption text-ink-3">Next, connect your own calendar.</p>
      </footer>
    </div>
  );
}
