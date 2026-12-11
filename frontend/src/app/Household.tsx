import { ChevronLeft, ChevronRight, Globe, KeyRound, Link2, LogOut, MapPin, PenLine, Plus, X } from "lucide-react";
import { useState } from "react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Sarah is the admin. Emma's invite is out, Sophie is a child, AI use is at 112 of 400 today.

type Member = {
  id: string;
  name: string;
  role: string;
  status: string;
  joined?: boolean;
  you?: boolean;
};

const PEOPLE: Member[] = [
  { id: "sarah", name: "Sarah", role: "Mom", status: "You, the admin", joined: true, you: true },
  { id: "william", name: "William", role: "Dad", status: "Joined", joined: true },
  { id: "ellie", name: "Ellie", role: "William’s mother", status: "Joined", joined: true },
  { id: "emma", name: "Emma", role: "Sarah’s sister", status: "Invited, not joined yet" },
  { id: "sophie", name: "Sophie", role: "Daughter, 8", status: "No phone. In every plan" },
];

const USED = 112;
const LIMIT = 400;

function Face({ name, joined, size = "size-10" }: { name: string; joined?: boolean; size?: string }) {
  return (
    <Avatar className={cn(size, "border border-line-strong")}>
      <AvatarFallback
        className={cn("text-[0.875rem] font-medium", joined ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

function Heading({ children }: { children: React.ReactNode }) {
  return <h2 className="mt-7 px-1 text-[0.8125rem] text-ink-3">{children}</h2>;
}

type Row = { icon: typeof Link2; label: string; hint?: string; value?: string; action?: string; fixed?: boolean };

function Rows({ rows }: { rows: Row[] }) {
  return (
    <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
      {rows.map(({ icon: Icon, label, hint, value, action, fixed }) => {
        const body = (
          <>
            <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
            <span className="min-w-0 flex-1">
              <span className="block text-[0.9375rem] text-ink">{label}</span>
              {hint && <span className="block text-[0.8125rem] text-ink-3">{hint}</span>}
            </span>
            {value && <span className="num shrink-0 text-[0.8125rem] text-ink-3">{value}</span>}
            {fixed ? null : action ? (
              <span className="shrink-0 text-[0.875rem] text-ink">{action}</span>
            ) : (
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            )}
          </>
        );
        return (
          <li key={label}>
            {fixed ? (
              <div className="flex min-h-14 items-center gap-3 px-4 py-3">{body}</div>
            ) : (
              <button type="button" className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
                {body}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** One person's admin actions. Signing out everywhere asks once more in place before it runs. */
function PersonSheet({ person, onClose }: { person: Member; onClose: () => void }) {
  const [confirming, setConfirming] = useState(() => new URLSearchParams(window.location.search).has("confirm"));
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-paper/70" />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="person-title"
        className="relative w-full max-w-[30rem] rounded-t-3xl border-t border-line-strong bg-pane px-5 pt-3 pb-[max(1.25rem,env(safe-area-inset-bottom))]"
      >
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center gap-3">
          <Face name={person.name} joined={person.joined} size="size-11" />
          <div className="min-w-0">
            <h2 id="person-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
              {person.name}
            </h2>
            <p className="text-[0.8125rem] text-ink-3">
              {person.role} · {person.status}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="-mt-1 ml-auto grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
          >
            <X className="size-[1.125rem]" strokeWidth={2} />
          </button>
        </header>

        <ul className="mt-4 divide-y divide-line border-y border-line">
          <li>
            <button type="button" className="flex min-h-14 w-full items-center gap-3 py-3 text-left active:bg-raised">
              <Link2 className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">Send a new link</span>
                <span className="block text-[0.8125rem] text-ink-3">For a new or lost phone. Works once.</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            </button>
          </li>
          <li>
            <button type="button" className="flex min-h-14 w-full items-center gap-3 py-3 text-left active:bg-raised">
              <PenLine className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">Name, role and driving</span>
                <span className="block text-[0.8125rem] text-ink-3">{person.role}, can’t drive</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            </button>
          </li>
        </ul>

        {confirming ? (
          <div className="mt-5 rounded-2xl border border-line-strong bg-raised p-4" role="alert">
            <p className="text-[0.9375rem] font-medium text-ink">Sign {person.name} out of every device?</p>
            <p className="mt-1 text-[0.8125rem] text-ink-2">
              {person.name}’s plans, private notes and agent stay. To come back, {person.name} needs a new link from you.
            </p>
            <div className="mt-3.5 flex gap-2">
              <button
                type="button"
                onClick={() => setConfirming(false)}
                className="h-10 flex-1 rounded-full border border-line-strong text-[0.875rem] text-ink-2 hover:text-ink active:bg-pane"
              >
                Keep signed in
              </button>
              <button
                type="button"
                className="h-10 flex-1 rounded-full bg-ink text-[0.875rem] font-medium text-paper active:opacity-85"
              >
                Sign out everywhere
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            className="mt-4 flex h-11 w-full items-center justify-center gap-2 rounded-full text-[0.9375rem] text-ink-2 hover:text-ink active:bg-raised"
          >
            <LogOut className="size-4" strokeWidth={1.75} />
            Sign {person.name} out everywhere
          </button>
        )}
      </section>
    </div>
  );
}

/** Admin only: the family's people, places, today's AI use and the recovery code. */
export function Household() {
  const [open, setOpen] = useState<Member | null>(() =>
    new URLSearchParams(window.location.search).has("sheet") ? PEOPLE[2] : null,
  );
  const share = USED / LIMIT;

  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back to settings"
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <h1 className="mx-auto text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">Our family</h1>
        <LogoMark className="mr-2.5 size-[1.375rem] text-ink" />
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <Heading>People</Heading>
        <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
          {PEOPLE.map((p) => (
            <li key={p.id}>
              <button
                type="button"
                onClick={() => !p.you && setOpen(p)}
                disabled={p.you}
                className="flex min-h-16 w-full items-center gap-3 px-4 py-3 text-left enabled:active:bg-raised"
              >
                <Face name={p.name} joined={p.joined} />
                <span className="min-w-0 flex-1">
                  <span className="block text-[0.9375rem] text-ink">
                    {p.name} <span className="text-ink-3">· {p.role}</span>
                  </span>
                  <span className={cn("block text-[0.8125rem]", p.joined ? "text-ink-2" : "text-ink-3")}>{p.status}</span>
                </span>
                {!p.you && <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />}
              </button>
            </li>
          ))}
          <li>
            <button type="button" className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
              <span className="grid size-10 place-items-center rounded-full border border-dashed border-line-strong">
                <Plus className="size-4 text-ink-2" strokeWidth={2} />
              </span>
              <span className="text-[0.9375rem] text-ink">Add someone</span>
            </button>
          </li>
        </ul>

        <Heading>Places</Heading>
        <Rows
          rows={[
            { icon: MapPin, label: "Places and travel times", hint: "2 places have no travel times yet", value: "7 places" },
            { icon: Globe, label: "Time zone", value: "Los Angeles (PST)", fixed: true },
          ]}
        />

        <Heading>AI use today</Heading>
        <section className="mt-2 rounded-2xl border border-line bg-pane px-4 py-3.5">
          <p className="flex items-baseline">
            <span className="num text-[0.9375rem] text-ink">
              {USED} <span className="text-ink-3">of {LIMIT} calls</span>
            </span>
            <span className="ml-auto text-[0.8125rem] text-ink-3">Resets at midnight</span>
          </p>
          <div
            role="meter"
            aria-label="AI calls used today"
            aria-valuemin={0}
            aria-valuemax={LIMIT}
            aria-valuenow={USED}
            className="mt-2.5 h-1 overflow-hidden rounded-full bg-line"
          >
            <div className="h-full rounded-full bg-ink-2" style={{ width: `${share * 100}%` }} />
          </div>
          <p className="mt-2.5 text-[0.8125rem] text-ink-3">
            A fix uses up to 40. When they run out, new fixes wait until midnight.
          </p>
        </section>

        <Heading>Admin</Heading>
        <Rows
          rows={[
            {
              icon: KeyRound,
              label: "Recovery code",
              hint: "Make a new one if someone may have seen it",
              action: "New code",
            },
          ]}
        />
      </main>

      {open && <PersonSheet person={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
