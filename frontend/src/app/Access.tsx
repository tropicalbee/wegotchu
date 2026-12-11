import { Check, ChevronLeft, Copy, KeyRound, Laptop, Smartphone, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";
import { useState } from "react";

// Four small access screens, all passwordless: setup code, recovery code, signed out, another device.

function Shell({ children, back, title }: { children: React.ReactNode; back?: boolean; title?: string }) {
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        {back ? (
          <button
            type="button"
            aria-label="Back"
            className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
          >
            <ChevronLeft className="size-5" strokeWidth={2} />
          </button>
        ) : (
          <span className="w-10" />
        )}
        {title ? (
          <h1 className="mx-auto text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">{title}</h1>
        ) : (
          <LogoMark className="mx-auto size-[1.375rem] text-ink" />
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
      <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">{children}</h1>
      <p className="mt-2 text-[0.9375rem] text-ink-2">{sub}</p>
    </>
  );
}

const field = "h-11 w-full rounded-xl border border-line-strong bg-pane px-3.5 text-[1rem] text-ink placeholder:text-ink-3";

/** First open on an empty server: the code the server printed once. */
export function SetupCode() {
  return (
    <Shell>
      <main className="min-h-0 flex-1 overflow-y-auto px-5">
        <Title sub="Open the setup link you were sent, or paste it here. It works once and makes you the family’s admin.">
          Set up wegotchu
        </Title>
        <label htmlFor="setup" className="mt-7 block text-[0.8125rem] text-ink-2">
          Setup link
        </label>
        <input id="setup" placeholder="Paste the link" autoComplete="off" spellCheck={false} className={`mt-1.5 ${field}`} />
        <p className="mt-1.5 text-[0.8125rem] text-ink-3">No link? Ask whoever set up wegotchu for your family.</p>
      </main>
      <Footer>
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Continue</Button>
      </Footer>
    </Shell>
  );
}

/** Shown once, right after setup: the admin's way back in without the server. */
export function RecoveryCode({ code = "", onSaved }: { code?: string; onSaved?: () => void }) {
  const [copied, setCopied] = useState(false);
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
          <p className="num font-mono text-[1.0625rem] leading-relaxed tracking-[0.02em] break-all text-ink">
            {code}
          </p>
          <Button
            disabled={!code}
            onClick={() => { void navigator.clipboard?.writeText(code).then(() => setCopied(true)).catch(() => setCopied(false)); }}
            variant="outline"
            className="mt-3 h-9 rounded-full border-line-strong bg-transparent px-3.5 text-[0.875rem] active:bg-raised"
          >
            <Copy className="size-4" strokeWidth={1.75} />
            {copied ? "Copied" : "Copy"}
          </Button>
        </div>
        <p className="mt-3 text-[0.8125rem] text-ink-3">Keep it in your password manager or somewhere only you can reach.</p>
      </main>
      <Footer>
        <Button onClick={onSaved} className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">
          <Check className="size-4" strokeWidth={2.5} />
          I saved it
        </Button>
      </Footer>
    </Shell>
  );
}

/** Signed out or on a new phone: no password to forget. */
export function SignedOut() {
  return (
    <Shell>
      <main className="min-h-0 flex-1 overflow-y-auto px-5">
        <Title sub="wegotchu has no passwords. Ask anyone in your family to send you a new link, or paste a code here.">
          Welcome back
        </Title>
        <label htmlFor="code" className="mt-7 block text-[0.8125rem] text-ink-2">
          Link or code
        </label>
        <input id="code" placeholder="Paste it here" autoComplete="off" spellCheck={false} className={`mt-1.5 ${field}`} />
        <p className="mt-6 text-[0.8125rem] text-ink-2">On your other phone or laptop already?</p>
        <p className="mt-1 text-[0.875rem] text-ink-3">Open Settings there, then Use on another device.</p>
      </main>
      <Footer>
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Continue</Button>
        <button type="button" className="mt-1 h-10 w-full text-[0.875rem] text-ink-2 hover:text-ink">
          I’m the admin and have a recovery code
        </button>
      </Footer>
    </Shell>
  );
}

const DEVICES = [
  { icon: Smartphone, name: "This phone", when: "Using now", current: true },
  { icon: Laptop, name: "Laptop", when: "Last used yesterday" },
];

/** Settings: a one-time link for your own other device, and the devices you are signed in on. */
export function AnotherDevice() {
  return (
    <Shell back title="Your devices">
      <main className="min-h-0 flex-1 overflow-y-auto px-5">
        <section className="mt-4 rounded-2xl border border-line-strong bg-pane p-4">
          <h2 className="text-[1rem] font-semibold tracking-[-0.01em] text-ink">Use on another device</h2>
          <p className="mt-1 text-[0.875rem] text-ink-2">Open this link there. It works once, for 15 minutes.</p>
          <p className="num mt-3 truncate rounded-xl border border-line bg-paper px-3.5 py-2.5 font-mono text-[0.8125rem] text-ink-2">
            wegotchu.app/app/join#code=wgi_Qx81…
          </p>
          <div className="mt-3 flex gap-2">
            <Button className="h-10 flex-1 rounded-full text-[0.875rem] active:opacity-85">Send to myself</Button>
            <Button
              variant="outline"
              className="h-10 rounded-full border-line-strong bg-transparent px-4 text-[0.875rem] active:bg-raised"
            >
              <Copy className="size-4" strokeWidth={1.75} />
              Copy
            </Button>
          </div>
        </section>

        <h2 className="mt-7 px-1 text-[0.8125rem] text-ink-3">Signed in on</h2>
        <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
          {DEVICES.map(({ icon: Icon, name, when, current }) => (
            <li key={name} className="flex min-h-14 items-center gap-3 px-4 py-3">
              <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">{name}</span>
                <span className="block text-[0.8125rem] text-ink-3">{when}</span>
              </span>
              {!current && (
                <button
                  type="button"
                  aria-label={`Sign out ${name}`}
                  className="grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
                >
                  <X className="size-4" strokeWidth={2} />
                </button>
              )}
            </li>
          ))}
        </ul>
      </main>
    </Shell>
  );
}
