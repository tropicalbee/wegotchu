import { useEffect } from "react";
import { ChevronLeft, ChevronRight, Link2, LogOut, Users } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { navigate } from "./navigation";
import { SettingsSkeleton } from "./OnboardingState";
import { prefetch } from "./screenCache";
import { settingsGroups, useSettings, type SettingsRow } from "./useSettings";

type Row = Pick<SettingsRow, "icon" | "label" | "value" | "hint" | "action" | "onClick" | "busy">;

function Group({ title, rows, note }: { title: string; rows: Row[]; note?: string }) {
  return (
    <section className="mt-7">
      <h2 className="px-1 text-[0.8125rem] text-ink-3">{title}</h2>
      <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
        {rows.map(({ icon: Icon, label, value, hint, action, onClick, busy }) => (
          <li key={label}>
            <button type="button" onClick={() => void onClick?.()} disabled={busy || !onClick} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised disabled:cursor-default">
              <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">{label}</span>
                {hint && <span className="block text-[0.8125rem] text-ink-3">{hint}</span>}
              </span>
              {value && <span className="shrink-0 text-[0.8125rem] text-ink-3">{value}</span>}
              {action ? (
                <span className="shrink-0 text-[0.875rem] text-ink">{action}</span>
              ) : onClick ? (
                <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
              ) : null}
            </button>
          </li>
        ))}
      </ul>
      {note && <p className="mt-2 px-1 text-[0.8125rem] text-ink-3">{note}</p>}
    </section>
  );
}

export function Settings({ client = api }: { client?: Api }) {
  const view = useSettings(client);
  useEffect(() => { prefetch(client, ["my-calendar"]); }, [client]);
  const data = view.data;
  const family = data?.me.household_name || "Our family";
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back to the family thread"
          onClick={() => navigate("/app")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <h1 className="mx-auto text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">Settings</h1>
        <LogoMark className="mr-2.5 size-[1.375rem] text-ink" />
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {view.status === "loading" && !data && <SettingsSkeleton className="mt-4" />}
        {view.errors.load && !data && (
          <div role="alert" className="mt-4 px-1 text-[0.875rem] text-ink-2">
            {view.errors.load}
            <Button variant="outline" className="mt-2 block rounded-full" onClick={() => void view.retry()}>Retry</Button>
          </div>
        )}
        {data && (
          <div className="mt-4 flex items-center gap-3 px-1">
            <Avatar className="size-12 border border-line-strong">
              <AvatarFallback className="bg-raised text-[1rem] font-medium text-ink-2">{data.me.name.charAt(0).toUpperCase()}</AvatarFallback>
            </Avatar>
            <div className="min-w-0">
              <p className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">{data.me.name}</p>
              <p className="text-[0.8125rem] text-ink-3">{[data.role, `in ${family}`].filter(Boolean).join(", ")}</p>
            </div>
          </div>
        )}

        {settingsGroups(view).map((group) => (
          <Group key={group.title} title={group.title} rows={group.rows} note={group.title === "Your calendar" ? undefined : group.about} />
        ))}
        {data && (
          <Group
            title="Another device"
            rows={[{ icon: Link2, label: "Use wegotchu on another device", hint: view.errors["device-link"] || view.flash["device-link"] || "A one-time link that works for 15 minutes", action: "Make a link", onClick: view.deviceLink, busy: view.pending["device-link"] }]}
          />
        )}
        {data?.me.admin && <Group title="Family" rows={[{ icon: Users, label: "Family", onClick: () => navigate("/app/family") }]} />}

        {data && (
          <Button
            variant="ghost"
            disabled={view.pending["sign-out"]}
            onClick={() => void view.signOut()}
            className="mt-8 h-11 w-full rounded-full text-[0.9375rem] text-ink-2 hover:text-ink active:bg-raised"
          >
            <LogOut className="size-4" strokeWidth={1.75} />
            Sign out of this phone
          </Button>
        )}
      </main>
    </div>
  );
}
