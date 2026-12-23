import { useEffect, useRef, useState } from "react";
import { ChevronLeft, HeartHandshake, Lock, Route } from "lucide-react";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";
import { RecoveryCode } from "./Access";
import api, { ApiError, type Api, type JoinReply } from "./api";
import { navigate } from "./navigation";

// Design state: Ellie opening the invite link Sarah sent her.

const POINTS = [
  { icon: Route, text: "When a plan breaks, wegotchu finds a fix and asks you before anything changes." },
  { icon: Lock, text: "Your agent keeps what you tell it private. Others only see yes, no or a counter." },
  { icon: HeartHandshake, text: "It keeps track of who covered last, so it doesn’t always land on you." },
];

export function Join({ client = api }: { client?: Api }) {
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [guest, setGuest] = useState(false);
  const [name, setName] = useState("");
  const [recover, setRecover] = useState(() => new URLSearchParams(window.location.search).has("recover"));
  // A link opened on a signed-in device waits here until someone chooses.
  const [held, setHeld] = useState<{ code: string; name: string } | null>(null);
  const [recoveryCode, setRecoveryCode] = useState("");
  const [newCode, setNewCode] = useState("");
  const signIn = async () => {
    if (!recoveryCode.trim() || joining.current) return;
    joining.current = true; setPending(true); setError("");
    try {
      const reply = await client.post<JoinReply & { recovery_code: string }>("/auth/recover", { recovery_code: recoveryCode.trim() });
      client.acceptSession(reply); setRecoveryCode(""); setNewCode(reply.recovery_code);
    } catch (reason) {
      setError(!(reason instanceof ApiError) ? "Can't reach wegotchu. Check your connection."
        : reason.status === 401 ? "That code doesn’t work. It may have been used already."
        : reason.status === 429 ? "Too many tries. Wait a few minutes." : reason.detail);
    } finally { joining.current = false; setPending(false); }
  };
  const guestJoin = async () => {
    if (!name.trim() || joining.current) return;
    joining.current = true; setPending(true); setError("");
    try { const reply = await client.post<{ token: string; person_id: string; admin: boolean }>("/demo/guest", { name: name.trim() }); client.acceptSession(reply); navigate("/app"); }
    catch (reason) { setError(reason instanceof ApiError ? reason.status === 404 ? "Guest access is off." : reason.detail : "Can't reach wegotchu. Check your connection."); }
    finally { joining.current = false; setPending(false); }
  };
  const started = useRef(false);
  const joining = useRef(false);
  const join = async (value: string) => {
    if (!value.trim() || joining.current) return;
    joining.current = true;
    setPending(true);
    setError("");
    try { await client.join(value.trim()); navigate("/app"); }
    catch (reason) { setError(reason instanceof ApiError ? reason.detail : "Can't reach wegotchu. Check your connection."); }
    finally { joining.current = false; setPending(false); }
  };
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const invite = new URLSearchParams(window.location.hash.slice(1)).get("code");
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    if (!invite) return;
    setCode(invite);
    if (!client.token()) { void join(invite); return; }
    void client.get<{ name: string }>("/me").then((me) => setHeld({ code: invite, name: me.name }), (reason) => {
      if (reason instanceof ApiError && reason.status === 401) void join(invite);
      else setHeld({ code: invite, name: "someone else" });
    });
  }, []);
  const switchMode = (next: boolean) => { setGuest(next); setError(""); };
  const switchRecover = (next: boolean) => { switched.current = true; setRecover(next); setRecoveryCode(""); setError(""); };
  // Switching moves focus to the new field; the first paint does not.
  const switched = useRef(recover);
  useEffect(() => { if (switched.current) document.getElementById(recover ? "recovery-code" : "invite-code")?.focus(); }, [recover]);
  const back = () => (guest ? switchMode(false) : recover ? switchRecover(false) : navigate("/"));
  if (held) return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col justify-center gap-3 bg-paper px-5 sm:border-x sm:border-line">
      <p className="text-center text-body text-ink-2">You’re signed in as {held.name} on this device.</p>
      {error && <p role="alert" className="text-center text-caption text-ink-3">{error}</p>}
      <Button disabled={pending} onClick={() => void join(held.code)} className="h-control w-full rounded-full text-body">{pending ? "Joining..." : "Join with this link"}</Button>
      <Button variant="outline" disabled={pending} onClick={() => navigate("/app")} className="h-control w-full rounded-full text-body">Stay signed in as {held.name}</Button>
    </div>
  );
  if (newCode) return <RecoveryCode code={newCode} onSaved={() => navigate("/app")} />;
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper px-5 sm:border-x sm:border-line">
      <header className="-mx-3 flex h-14 shrink-0 items-center pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label={guest || recover ? "Back to invitation code" : "Back to home"}
          onClick={back}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
      </header>

      <main className="flex min-h-0 flex-1 flex-col overflow-y-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <LogoMark className="mx-auto mt-6 h-14 text-ink" />

        <h1 className="mt-6 text-center text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">
          {guest ? "Try wegotchu" : recover ? "Welcome back" : "Join your family"}
        </h1>
        <p className="mt-2 text-center text-body text-ink-2">
          {guest
            ? "Join the example family as a new member and see how a broken plan gets fixed."
            : recover ? "Lost your phone, or signed out everywhere? Your recovery code gets you back in."
            : "Open the invitation link your family sent you, or paste its code below."}
        </p>

        {!recover && <ul className="mt-9 flex flex-col gap-4">
          {POINTS.map(({ icon: Icon, text }) => (
            <li key={text} className="flex gap-3">
              <Icon className="mt-0.5 size-[1.125rem] shrink-0 text-ink-3" strokeWidth={1.75} />
              <p className="text-body text-ink-2">{text}</p>
            </li>
          ))}
        </ul>}
      </main>

      <footer className="shrink-0 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        {guest ? (
          <form onSubmit={(event) => { event.preventDefault(); void guestJoin(); }}>
            <label htmlFor="guest-name" className="text-caption text-ink-3">Your name</label>
            <input id="guest-name" autoComplete="given-name" maxLength={40} value={name} onChange={(event) => setName(event.target.value)} disabled={pending} className="mt-2 mb-3 h-control w-full rounded-full border border-line-strong bg-paper px-4 text-field text-ink" />
            {error && <p role="alert" className="mb-3 text-caption text-ink-3">{error}</p>}
            <Button disabled={pending || !name.trim()} type="submit" className="h-control w-full rounded-full text-body active:opacity-85">{pending ? "Joining..." : "Continue"}</Button>
          </form>
        ) : recover ? (
          <>
            <form onSubmit={(event) => { event.preventDefault(); void signIn(); }}>
              <label htmlFor="recovery-code" className="text-caption text-ink-3">Recovery code</label>
              <input id="recovery-code" autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={recoveryCode} onChange={(event) => setRecoveryCode(event.target.value)} disabled={pending} className="mt-2 h-control w-full rounded-full border border-line-strong bg-paper px-4 text-field text-ink" />
              <p className="mt-2 mb-3 px-1 text-caption text-ink-3">It works once. You get a new one to save right after.</p>
              {error && <p role="alert" className="mb-3 text-caption text-ink-3">{error}</p>}
              <Button disabled={pending || !recoveryCode.trim()} type="submit" className="h-control w-full rounded-full text-body active:opacity-85">{pending ? "Checking..." : "Sign in"}</Button>
            </form>
            <button type="button" onClick={() => switchRecover(false)} className="mt-1 h-control w-full rounded-full text-body text-ink-2 hover:text-ink">I have an invitation instead</button>
          </>
        ) : (
          <>
            <form onSubmit={(event) => { event.preventDefault(); void join(code); }}>
              <label htmlFor="invite-code" className="text-caption text-ink-3">Invitation code</label>
              <input id="invite-code" autoComplete="off" autoCapitalize="none" autoCorrect="off" value={code} onChange={(event) => setCode(event.target.value)} disabled={pending} className="mt-2 mb-3 h-control w-full rounded-full border border-line-strong bg-paper px-4 text-field text-ink" />
              {error && <p role="alert" className="mb-3 text-caption text-ink-3">{error}</p>}
              <Button disabled={pending || !code.trim()} type="submit" className="h-control w-full rounded-full text-body active:opacity-85">{pending ? "Joining..." : "Join family"}</Button>
            </form>
            <button type="button" onClick={() => switchRecover(true)} className="mt-1 h-control w-full rounded-full text-body text-ink-2 hover:text-ink">I have a recovery code</button>
            {import.meta.env.VITE_DEMO_GUESTS === "true" && (
              <button type="button" onClick={() => switchMode(true)} className="mt-1 h-control w-full text-body text-ink-2 hover:text-ink">No invitation? Try as a new member</button>
            )}
          </>
        )}
      </footer>
    </div>
  );
}
