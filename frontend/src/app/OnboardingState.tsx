import { Button } from "@/components/ui/button";
import { OfflineBanner } from "./ThreadStates";
import type { HookStatus } from "./useOnboarding";

export function OnboardingState({ status, error, retry }: { status: HookStatus; error?: string; retry: () => unknown }) {
  if (status === "offline") return <OfflineBanner />;
  if (status === "loading") return <div aria-label="Loading" aria-busy className="mt-6 space-y-3 motion-safe:animate-pulse"><div className="h-11 rounded-xl bg-raised" /><div className="h-11 rounded-xl bg-raised" /></div>;
  if (status === "error") return <div role="alert" className="mt-3 text-[0.8125rem] text-ink-3"><p>{error}</p><Button variant="outline" onClick={() => void retry()}>Retry</Button></div>;
  return null;
}

export function FieldError({ message }: { message?: string }) { return message ? <p role="alert" className="mt-1.5 text-[0.8125rem] text-ink-3">{message}</p> : null; }
