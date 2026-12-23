import { Check, ChevronLeft, Copy, KeyRound } from "lucide-react";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";
import { useState } from "react";
import api, { ApiError, type Api } from "./api";
import { navigate } from "./navigation";
import { FieldError } from "./OnboardingState";
import { COPY_FAILED, copyText } from "./copy";
import { Sheet } from "./Sheet";

// Two small access screens, both passwordless: the recovery code and signed out.

function Shell({ children, back, title }: { children: React.ReactNode; back?: boolean; title?: string }) {
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        {back ? (
          <button
            type="button"
            aria-label="Back"
            onClick={() => navigate("/app/join")}
            className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
          >
            <ChevronLeft className="size-5" strokeWidth={2} />
          </button>
        ) : (
          <span className="w-10" />
        )}
        {title ? (
          <h1 className="mx-auto text-body font-semibold tracking-[-0.01em] text-ink">{title}</h1>
        ) : (
          <LogoMark className="mx-auto h-7 text-ink" />
        )}
        <span className="w-10" />
      </header>
      {children}
    </div>
  );
}

function Footer({ children }: { children: React.ReactNode }) {
  return <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">{children}</footer>;
}

function Title({ children, sub }: { children: React.ReactNode; sub: string }) {
  return (
    <>
      <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">{children}</h1>
      <p className="mt-2 text-body text-ink-2">{sub}</p>
    </>
  );
}

const field = "h-control w-full rounded-xl border border-line-strong bg-pane px-3.5 text-field text-ink placeholder:text-ink-3";

/** Shown once, right after setup: the admin's way back in without the server. */
export function RecoveryCode({ code = "", onSaved }: { code?: string; onSaved?: () => void }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  return (
    <Shell>
      <main className="min-h-0 flex-1 overflow-y-auto px-5">
        <span className="mt-6 grid size-11 place-items-center rounded-full border border-line-strong">
          <KeyRound className="size-5 text-ink-2" strokeWidth={1.75} />
        </span>
        <Title sub="If you lose this phone, this code signs you back in as admin. We show it only once.">
          Save your recovery code
        </Title>
        <div className="mt-7 rounded-2xl border border-line-strong bg-pane p-4">
          <p className="num font-mono text-title leading-relaxed tracking-[0.02em] break-all text-ink">
            {code}
          </p>
          <Button
            disabled={!code}
            onClick={() => void copyText(code).then(setCopied)}
            variant="outline"
            className="mt-3 h-control-sm rounded-full border-line-strong bg-transparent px-3.5 text-caption active:bg-raised"
          >
            <Copy className="size-4" strokeWidth={1.75} />
            {copied ? "Copied" : "Copy"}
          </Button>
          {copied === false && <p role="alert" className="mt-2 text-caption text-ink-2">{COPY_FAILED}</p>}
        </div>
        <p className="mt-3 text-caption text-ink-3">Keep it in your password manager or somewhere only you can reach.</p>
      </main>
      <Footer>
        <Button onClick={onSaved} className="h-control w-full rounded-full text-body active:opacity-85">
          <Check className="size-4" strokeWidth={2.5} />
          I saved it
        </Button>
      </Footer>
    </Shell>
  );
}

/** Asked once before an admin signs out. */
export function SignOutAsk({ onClose, confirm }: { onClose: () => void; confirm: () => void }) {
  return <Sheet title="Sign out?" onClose={onClose}>
    <p className="mt-2 text-body text-ink-2 [text-wrap:pretty]">Do you have your recovery code? Without it, another admin has to let you back in.</p>
    <div className="mt-5 grid grid-cols-2 gap-3">
      <Button variant="outline" onClick={onClose} className="h-control rounded-full text-body">Stay</Button>
      <Button onClick={confirm} className="h-control rounded-full text-body">Sign out</Button>
    </div>
  </Sheet>;
}

/** Signed out or on a new phone: no password to forget. */
export function SignedOut({ client = api }: { client?: Api }) {
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const join = async () => {
    const value = code.trim();
    if (!value || pending) return;
    setPending(true);
    setError("");
    try { await client.join(value); navigate("/app"); }
    catch (reason) { setError(reason instanceof ApiError ? reason.detail : "Can't reach wegotchu. Check your connection."); }
    finally { setPending(false); }
  };
  return (
    <Shell back>
      <main className="min-h-0 flex-1 overflow-y-auto px-5">
        <Title sub="Use your recovery code to get back in, or ask the person who set up your family for a new link.">
          Welcome back
        </Title>
        <Button variant="outline" onClick={() => navigate("/app/join?recover")} className="mt-4 h-control w-full rounded-full border-line-strong bg-transparent text-body text-ink">I have a recovery code</Button>
        <label htmlFor="code" className="mt-7 block text-caption text-ink-2">
          Link or code
        </label>
        <input id="code" value={code} onChange={(event) => setCode(event.target.value)} disabled={pending} placeholder="Paste it here" autoComplete="off" spellCheck={false} className={`mt-1.5 ${field}`} />
        <FieldError message={error} />
        <p className="mt-6 text-caption text-ink-2">On your other phone or laptop already?</p>
        <p className="mt-1 text-body text-ink-3">Open Settings there, then Use on another device.</p>
      </main>
      <Footer>
        <Button disabled={!code.trim() || pending} onClick={() => void join()} className="h-control w-full rounded-full text-body active:opacity-85">{pending ? "Checking..." : "Continue"}</Button>
      </Footer>
    </Shell>
  );
}
