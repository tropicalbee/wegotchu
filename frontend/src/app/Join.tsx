import { useEffect, useRef, useState } from "react";
import { HeartHandshake, Lock, Route } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { LogoMark } from "../landing/Logo";
import api, { ApiError, type Api } from "./api";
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
  const started = useRef(false);
  const joining = useRef(false);
  const join = async (value: string) => {
    if (!value.trim() || joining.current) return;
    joining.current = true;
    setPending(true);
    setError("");
    try { await client.join(value.trim()); navigate("/app"); }
    catch (reason) { setError(reason instanceof ApiError ? reason.detail : "Can’t reach wegotchu. Check your connection."); }
    finally { joining.current = false; setPending(false); }
  };
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const invite = new URLSearchParams(window.location.hash.slice(1)).get("code");
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    if (invite) { setCode(invite); void join(invite); }
  }, []);
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper px-5 sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center justify-center pt-[env(safe-area-inset-top)]">
        <LogoMark className="size-[1.375rem] text-ink" />
      </header>

      <main className="flex min-h-0 flex-1 flex-col overflow-y-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <span aria-hidden className="mt-10 flex justify-center -space-x-2">
          {["Family"].map((name) => (
            <Avatar key={name} className="size-11 border border-line-strong ring-[3px] ring-paper">
              <AvatarFallback className="bg-raised text-[0.9375rem] font-medium text-ink-2">{name[0]}</AvatarFallback>
            </Avatar>
          ))}
        </span>

        <h1 className="mt-6 text-center text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">
          Join your family
        </h1>
        <p className="mt-2 text-center text-[0.9375rem] text-ink-2">Use your invitation to plan pickups, rides and appointments together.</p>

        <ul className="mt-9 flex flex-col gap-4">
          {POINTS.map(({ icon: Icon, text }) => (
            <li key={text} className="flex gap-3">
              <Icon className="mt-0.5 size-[1.125rem] shrink-0 text-ink-3" strokeWidth={1.75} />
              <p className="text-[0.9375rem] text-ink-2">{text}</p>
            </li>
          ))}
        </ul>
      </main>

      <footer className="shrink-0 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <form onSubmit={(event) => { event.preventDefault(); void join(code); }}>
          <label htmlFor="invite-code" className="text-[0.8125rem] text-ink-3">Invitation code</label>
          <input id="invite-code" autoComplete="off" value={code} onChange={(event) => setCode(event.target.value)} disabled={pending} className="mt-2 mb-3 h-11 w-full rounded-full border border-line-strong bg-paper px-4 text-[1rem] text-ink" />
          {error && <p role="alert" className="mb-3 text-[0.8125rem] text-ink-3">{error}</p>}
          <Button disabled={pending || !code.trim()} type="submit" className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">{pending ? "Joining..." : "Join family"}</Button>
        </form>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">Ask your family for your own invitation link.</p>
      </footer>
    </div>
  );
}
