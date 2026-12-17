import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { OfflineBanner } from "./ThreadStates";
import type { HookStatus } from "./useOnboarding";

export function OnboardingState({ status, error, retry }: { status: HookStatus; error?: string; retry: () => unknown }) {
  if (status === "offline") return <OfflineBanner />;
  if (status === "loading") return <div role="status" aria-label="Loading" aria-busy="true" className="mt-6 space-y-3"><Skeleton className="h-11 rounded-xl" /><Skeleton className="h-11 rounded-xl" /></div>;
  if (status === "error") return <div role="alert" className="mt-3 text-[0.8125rem] text-ink-3"><p>{error}</p><Button variant="outline" onClick={() => void retry()}>Retry</Button></div>;
  return null;
}

/** The settings page before its data arrives: a title line and three rows for each of four groups. */
export function SettingsSkeleton({ className }: { className?: string }) {
  return (
    <div role="status" aria-busy="true" aria-label="Loading your settings" className={className}>
      {[0, 1, 2, 3].map((group) => (
        <div key={group} className="mt-7 first:mt-0">
          <Skeleton className="h-4 w-28" />
          <div className="mt-2 space-y-px overflow-hidden rounded-2xl border border-line">
            {[0, 1, 2].map((row) => <Skeleton key={row} className="h-14 rounded-none" />)}
          </div>
        </div>
      ))}
    </div>
  );
}

export function FieldError({ message }: { message?: string }) { return message ? <p role="alert" className="mt-1.5 text-[0.8125rem] text-ink-3">{message}</p> : null; }
