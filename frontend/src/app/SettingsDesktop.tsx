import { CalendarCheck, ChevronRight, Laptop, Link2, Lock, LogOut, NotebookPen, RefreshCw, Smartphone } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Face, Sidebar } from "./Desktop";

// Design state: Sarah (admin) on her laptop. The same groups as the phone Settings, laid out as label beside
// panel. Layout only: wiring reads GET /me, /me/calendar-link, /me/devices and the feed and Google status.

type Row = {
  icon: typeof Link2;
  label: string;
  hint?: string;
  value?: string;
  action?: string;
  quiet?: boolean;
};

function Rows({ rows }: { rows: Row[] }) {
  return (
    <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
      {rows.map(({ icon: Icon, label, hint, value, action, quiet }) => (
        <li key={label} className={cn("flex min-h-14 items-center gap-3 px-4 py-3", !action && value && "cursor-pointer hover:bg-raised/60")}>
          <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
          <span className="min-w-0 flex-1">
            <span className="block text-[0.9375rem] text-ink">{label}</span>
            {hint && <span className="block text-[0.8125rem] text-ink-3">{hint}</span>}
          </span>
          {value && <span className="num shrink-0 text-[0.8125rem] text-ink-3">{value}</span>}
          {!action && value && <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />}
          {action && (
            <Button
              variant="outline"
              className={cn(
                "h-8 shrink-0 rounded-full border-line-strong px-3.5 text-[0.8125rem]",
                quiet ? "text-ink-3 hover:text-ink" : "text-ink-2 hover:text-ink",
              )}
            >
              {action}
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}

function Section({ title, about, children }: { title: string; about: string; children: React.ReactNode }) {
  return (
    <section className="grid grid-cols-1 gap-4 border-t border-line py-8 lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-10">
      <div>
        <h2 className="text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">{title}</h2>
        <p className="mt-1 text-[0.8125rem] leading-relaxed text-ink-3">{about}</p>
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}

/** Laptop Settings: your calendar in, fixes out, your agent, and where you are signed in. */
export function SettingsDesktop() {
  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 text-[0.875rem]">
        <LogoMark className="size-[1.375rem] text-ink" />
        <span className="text-ink-3">Our family</span>
        <span className="text-ink-3">/</span>
        <span className="text-ink">Settings</span>
        <span className="ml-auto flex items-center gap-3">
          <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">mock</span>
          <Face name="Sarah" className="size-7" />
        </span>
      </header>
      <div className="grid min-h-0 flex-1 grid-cols-[14rem_minmax(0,1fr)] xl:grid-cols-[15rem_minmax(0,1fr)]">
        <Sidebar active="Settings" />
        <main className="min-h-0 overflow-y-auto [scrollbar-width:none]">
          <div className="mx-auto w-full max-w-[56rem] px-8 pt-8 pb-12">
            <div className="flex items-center gap-3 pb-8">
              <Face name="Sarah" className="size-12 text-[1rem]" />
              <div className="min-w-0">
                <h1 className="text-[1.25rem] font-semibold tracking-[-0.02em] text-ink">Settings</h1>
                <p className="text-[0.875rem] text-ink-3">Sarah, Mom, admin of Our family</p>
              </div>
              <Button variant="outline" className="ml-auto h-8 rounded-full border-line-strong px-3.5 text-[0.8125rem] text-ink-2 hover:text-ink">
                Edit name
              </Button>
            </div>

            <Section title="Your calendar" about="Where wegotchu reads your plans from. It checks the link every hour.">
              <Rows
                rows={[
                  { icon: Link2, label: "Work calendar link", hint: "Synced 12 min ago", action: "Sync now" },
                  { icon: CalendarCheck, label: "Plans added by hand", value: "1", action: "Add" },
                ]}
              />
            </Section>

            <Section title="Send fixes back" about="Approved fixes show up in the calendar you already use.">
              <Rows
                rows={[
                  { icon: RefreshCw, label: "Google Calendar", hint: "Not connected", action: "Connect" },
                  { icon: CalendarCheck, label: "Subscribe link", hint: "For Apple or Outlook calendars", action: "Copy link" },
                ]}
              />
            </Section>

            <Section title="Your agent" about="Only your agent reads these. Your family sees its yes, no or counter.">
              <Rows
                rows={[
                  { icon: NotebookPen, label: "Private notes", value: "2" },
                  { icon: Lock, label: "What can change if it clashes", value: "3 plans" },
                ]}
              />
            </Section>

            <Section title="Signed in" about="Signing one out leaves your others working.">
              <Rows
                rows={[
                  { icon: Laptop, label: "This computer", hint: "Signed in 1 Dec, in use now" },
                  { icon: Smartphone, label: "Signed in 23 Nov", hint: "Last used today 08:12", action: "Sign out", quiet: true },
                ]}
              />
              <div className="mt-3 flex items-center gap-4 rounded-2xl border border-line px-4 py-3.5">
                <span className="min-w-0 flex-1">
                  <span className="block text-[0.9375rem] text-ink">Use wegotchu on another device</span>
                  <span className="block text-[0.8125rem] text-ink-3">A one-time link that works for 15 minutes</span>
                </span>
                <Button className="h-8 shrink-0 rounded-full px-3.5 text-[0.8125rem]">Make a link</Button>
              </div>
            </Section>

            <div className="border-t border-line pt-6">
              <Button variant="outline" className="h-9 rounded-full border-line-strong px-4 text-[0.875rem] text-ink-2 hover:text-ink">
                <LogOut className="size-4" strokeWidth={1.75} />
                Sign out of this computer
              </Button>
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
