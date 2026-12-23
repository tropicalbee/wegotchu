import { useEffect } from "react";
import { ChevronRight, LogOut } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import api, { type Api } from "./api";
import { SignOutAsk } from "./Access";
import { AlertsRow } from "./AlertsRow";
import { ReachNote } from "./ReachNote";
import { Face, LaptopShell, Section } from "./LaptopShell";
import { SettingsSkeleton } from "./OnboardingState";
import { prefetch } from "./screenCache";
import { settingsGroups, useSettings, type SettingsRow } from "./useSettings";
import { go } from "./navigation";

function Rows({ rows }: { rows: SettingsRow[] }) {
  return (
    <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
      {rows.map(({ icon: Icon, label, hint, value, action, quiet, onClick, busy, selectable }) => {
        const body = (
          <>
            <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
            <span className="min-w-0 flex-1">
              <span className="block text-body text-ink">{label}</span>
              {hint && <span className="block truncate text-caption text-ink-3">{hint}</span>}
            </span>
            {value && <span className="num shrink-0 text-caption text-ink-3">{value}</span>}
          </>
        );
        return (
          <li key={label}>
            {action ? (
              <div className="flex min-h-14 items-center gap-3 px-4 py-3">
                {body}
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => void onClick?.()}
                  className={cn("h-control-sm shrink-0 rounded-full border-line-strong px-3.5 text-caption", quiet ? "text-ink-3 hover:text-ink" : "text-ink-2 hover:text-ink")}
                >
                  {action}
                </Button>
              </div>
            ) : onClick ? (
              <button type="button" onClick={() => void onClick()} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left hover:bg-raised/60">
                {body}
                <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
              </button>
            ) : (
              <div className="flex min-h-14 items-center gap-3 px-4 py-3">{body}</div>
            )}
            {selectable && <p className="select-all break-all px-4 pb-3 text-caption text-ink-2">{selectable}</p>}
          </li>
        );
      })}
    </ul>
  );
}

/** Laptop Settings: your calendar in, fixes out, your agent, and where you are signed in. */
export function SettingsDesktop({ client = api }: { client?: Api }) {
  const view = useSettings(client);
  useEffect(() => { prefetch(client, ["my-calendar"]); }, [client]);
  const data = view.data;
  const family = data?.me.household_name || "Our family";
  return (
    <LaptopShell active="Settings" client={client} mainClassName="overflow-y-auto [scrollbar-width:none]">
      <div className="mx-auto w-full max-w-[56rem] px-8 pt-8 pb-12">
        <div className="relative mb-8 flex w-fit items-center gap-3 rounded-2xl pr-3 hover:bg-raised/60">
          {data && <Face name={data.me.name} className="size-12 [&>*]:text-title" />}
          <div className="min-w-0">
            <h1 className="text-heading font-semibold tracking-[-0.02em] text-ink">Settings</h1>
            {data && (
              <a href="/app/profile" onClick={(event) => go(event, "/app/profile")} className="block text-body text-ink-3 outline-none after:absolute after:inset-0 after:rounded-2xl after:content-[''] focus-visible:after:ring-2 focus-visible:after:ring-ink/70">
                {[data.me.name, data.role, data.me.admin ? `admin of ${family}` : `in ${family}`].filter(Boolean).join(", ")}
              </a>
            )}
          </div>
        </div>
        {view.status === "loading" && !data && <SettingsSkeleton />}
        {view.errors.load && !data && (
          <div role="alert" className="text-body text-ink-2">
            {view.errors.load}
            <Button variant="outline" className="ml-3 h-control-sm text-caption rounded-full" onClick={() => void view.retry()}>Retry</Button>
          </div>
        )}
        {settingsGroups(view).map((group) => (
          <Section key={group.title} title={group.title} about={group.about}>
            <Rows rows={group.rows} />
            {group.title === "Signed in" && (
              <div className="mt-3 flex items-center gap-4 rounded-2xl border border-line px-4 py-3.5">
                <span className="min-w-0 flex-1">
                  <span className="block text-body text-ink">Use wegotchu on another device</span>
                  <span aria-live="polite" className="block text-caption text-ink-3">
                    {view.errors["device-link"] || view.flash["device-link"] || "A one-time link that works for 15 minutes"}
                  </span>
                </span>
                <Button disabled={view.pending["device-link"]} onClick={() => void view.deviceLink()} className="h-control-sm shrink-0 rounded-full px-3.5 text-caption">
                  Make a link
                </Button>
              </div>
            )}
            {group.title === "Signed in" && view.uncopied["device-link"] && <p className="mt-2 select-all break-all px-4 text-caption text-ink-2">{view.uncopied["device-link"]}</p>}
            {group.title === "Signed in" && <ReachNote className="px-4" />}
          </Section>
        ))}
        {data && (
          <Section title="This computer" about="Alerts are set for each device on its own.">
            <AlertsRow client={client} />
          </Section>
        )}
        {data && (
          <div className="border-t border-line pt-6">
            <Button
              variant="outline"
              disabled={view.pending["sign-out"]}
              onClick={() => void view.signOut()}
              className="h-control-sm rounded-full border-line-strong px-4 text-caption text-ink-2 hover:text-ink"
            >
              <LogOut className="size-4" strokeWidth={1.75} />
              Sign out of this computer
            </Button>
            {view.errors["sign-out"] && <p role="alert" className="mt-2 text-caption text-ink-2">{view.errors["sign-out"]}</p>}
          </div>
        )}
      </div>
      {view.asking && <SignOutAsk onClose={view.stay} confirm={view.leave} />}
    </LaptopShell>
  );
}
