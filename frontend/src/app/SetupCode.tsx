import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";
import { navigate } from "./navigation";
import { extractSetup, setupDraft } from "./onboarding";
import { FieldError } from "./OnboardingState";

export function SetupCode() {
  const [value, setValue] = useState("");
  const [error, setError] = useState(setupDraft().error);
  useEffect(() => {
    const code = new URLSearchParams(location.hash.slice(1)).get("setup");
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    if (code) { setupDraft(code, ""); navigate("/app/start"); }
  }, []);
  return <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
    <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]"><span className="w-10" /><LogoMark className="mx-auto size-[1.375rem] text-ink" /><span className="w-10" /></header>
    <main className="min-h-0 flex-1 overflow-y-auto px-5">
      <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Set up wegotchu</h1>
      <p className="mt-2 text-[0.9375rem] text-ink-2">Open the setup link you were sent, or paste it here.</p>
      <label htmlFor="setup" className="mt-7 block text-[0.8125rem] text-ink-2">Setup link or code</label>
      <input id="setup" value={value} onChange={(event) => setValue(event.target.value)} autoComplete="off" spellCheck={false} className="mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-pane px-3.5 text-[1rem] text-ink placeholder:text-ink-3" />
      <FieldError message={error} />
      <p className="mt-1.5 text-[0.8125rem] text-ink-3">Find the code in the server console.</p>
    </main>
    <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]"><Button disabled={!value.trim()} onClick={() => { const code = extractSetup(value); if (!code) { setError("Paste a setup link or code"); return; } setupDraft(code, ""); setValue(""); navigate("/app/start"); }} className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Continue</Button></footer>
  </div>;
}
