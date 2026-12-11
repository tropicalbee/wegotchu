import { CalendarCheck, ChevronLeft, ChevronRight, Link2, Lock, LogOut, NotebookPen, RefreshCw } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";

// Design state: Ellie's settings, her iPhone calendar linked, Google not connected.

type Row = { icon: typeof Link2; label: string; value?: string; hint?: string; action?: string };

function Group({ title, rows, note }: { title: string; rows: Row[]; note?: string }) {
  return (
    <section className="mt-7">
      <h2 className="px-1 text-[0.8125rem] text-ink-3">{title}</h2>
      <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
        {rows.map(({ icon: Icon, label, value, hint, action }) => (
          <li key={label}>
            <button type="button" className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
              <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">{label}</span>
                {hint && <span className="block text-[0.8125rem] text-ink-3">{hint}</span>}
              </span>
              {value && <span className="shrink-0 text-[0.8125rem] text-ink-3">{value}</span>}
              {action ? (
                <span className="shrink-0 text-[0.875rem] text-ink">{action}</span>
              ) : (
                <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
              )}
            </button>
          </li>
        ))}
      </ul>
      {note && <p className="mt-2 px-1 text-[0.8125rem] text-ink-3">{note}</p>}
    </section>
  );
}

export function Settings() {
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back to the family thread"
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <h1 className="mx-auto text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">Settings</h1>
        <LogoMark className="mr-2.5 size-[1.375rem] text-ink" />
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <div className="mt-4 flex items-center gap-3 px-1">
          <Avatar className="size-12 border border-line-strong">
            <AvatarFallback className="bg-raised text-[1rem] font-medium text-ink-2">E</AvatarFallback>
          </Avatar>
          <div className="min-w-0">
            <p className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">Ellie</p>
            <p className="text-[0.8125rem] text-ink-3">William’s mother, in Our family</p>
          </div>
          <button type="button" className="ml-auto h-9 rounded-full border border-line-strong px-3.5 text-[0.875rem] text-ink-2 hover:text-ink">
            Edit
          </button>
        </div>

        <Group
          title="Your calendar"
          rows={[
            { icon: Link2, label: "iPhone calendar link", hint: "Synced 12 min ago", action: "Sync" },
            { icon: CalendarCheck, label: "Plans added by hand", value: "2" },
          ]}
        />

        <Group
          title="Send fixes back"
          rows={[
            { icon: RefreshCw, label: "Google Calendar", hint: "Fixes appear in a wegotchu calendar", action: "Connect" },
            { icon: CalendarCheck, label: "Subscribe link", hint: "For Apple or Outlook calendars", action: "Copy" },
          ]}
          note="Your plans only change after everyone affected approves."
        />

        <Group
          title="Your agent"
          rows={[
            { icon: NotebookPen, label: "Private notes", value: "2" },
            { icon: Lock, label: "What can change if it clashes", value: "2 plans" },
          ]}
          note="Locked to you. Your family only sees your agent’s yes, no or counter."
        />

        <Button
          variant="ghost"
          className="mt-8 h-11 w-full rounded-full text-[0.9375rem] text-ink-2 hover:text-ink active:bg-raised"
        >
          <LogOut className="size-4" strokeWidth={1.75} />
          Sign out of this phone
        </Button>
      </main>
    </div>
  );
}
