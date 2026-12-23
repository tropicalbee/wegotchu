import { useEffect, useRef, useState } from "react";
import api, { type Api } from "./api";
import { navigate, returnTo } from "./navigation";
import { useNotes, NOTE_IDEAS } from "./useNotes";
import { OnboardingState, FieldError } from "./OnboardingState";
import { ChevronLeft, Lock, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Ellie adding the things only her agent should know.

export function Notes({ client = api }: { client?: Api }) {
  const state = useNotes(client);
  const [text, setText] = useState("");
  const origin = returnTo();
  const undo = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const offered = useRef<object | null>(null);
  // The tapped X is gone, so focus moves to Undo once it can take it, and only once for each removal.
  useEffect(() => {
    if (state.pending.note || !state.removed || offered.current === state.removed) return;
    offered.current = state.removed;
    undo.current?.focus();
  }, [state.removed, state.pending.note]);
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back" onClick={() => navigate(origin ?? "/app/understood")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto h-7 text-ink" />
        <span className="num w-10 text-right text-caption text-ink-3">{origin ? null : "3 of 3"}</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">Just for your agent</h1>
        <p className="mt-2 flex items-start gap-1.5 text-body text-ink-2">
          <Lock className="mt-1 size-3.5 shrink-0 text-ink-3" strokeWidth={2} />
          Locked to you. Your family only sees your agent’s yes, no or counter.
        </p>

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} /><FieldError message={state.errors.note} />
        <ul className="mt-6 divide-y divide-line border-y border-line">
          {(state.data?.notes ?? []).map((n) => (
            <li key={n.id} className="flex items-center gap-3 py-3">
              <span className="min-w-0 flex-1">
                <span className="block text-body text-ink">{n.text}</span>
                <span className="block text-caption text-ink-3">{n.kind}</span>
              </span>
              <button
                type="button"
                aria-label={`Remove ${n.text}`} disabled={state.pending.note} onClick={() => void state.remove(n)}
                className="grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink disabled:opacity-40"
              >
                <X className="size-4" strokeWidth={2} />
              </button>
            </li>
          ))}
        </ul>
        {state.removed && (
          <div className="mt-2 flex items-center justify-between gap-3">
            <p id="removed" role="status" className="text-caption text-ink-2">Removed.</p>
            <button ref={undo} type="button" aria-describedby="removed" disabled={state.pending.note} onClick={async () => { if (await state.undo()) field.current?.focus(); }} className="h-control-sm rounded-full border border-line-strong px-4 text-caption font-medium text-ink hover:bg-raised">Undo</button>
          </div>
        )}

        <label htmlFor="note" className="mt-6 block text-caption text-ink-2">
          Add a note ({text.length}/280)
        </label>
        <div className="mt-1.5 flex gap-2">
          <input
            ref={field} id="note" value={text} maxLength={280} onChange={(event) => setText(event.target.value)}
            placeholder="For your agent only"
            className="h-control min-w-0 flex-1 rounded-xl border border-line-strong bg-pane px-3.5 text-field text-ink placeholder:text-ink-3"
          />
          <Button disabled={state.pending.note || !text.trim()} onClick={async () => { if (await state.add(text)) setText(""); }} variant="outline" className="h-control rounded-xl border-line-strong bg-transparent px-4 text-body active:bg-raised">
            Add
          </Button>
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          {NOTE_IDEAS.map((idea) => (
            <button
              key={idea} disabled={state.pending.note || state.data?.notes.some((n) => n.text === idea)} onClick={() => void state.add(idea, true)}
              type="button"
              className={cn(
                "h-control-sm rounded-full border border-dashed border-line-strong px-3.5 text-caption text-ink-2 transition-colors hover:text-ink active:bg-raised",
              )}
            >
              {idea}
            </button>
          ))}
        </div>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button onClick={() => (origin ? navigate(origin) : state.done())} className="h-control w-full rounded-full text-body active:opacity-85">{origin ? "Done" : "Finish"}</Button>
        <p className="mt-2.5 text-center text-caption text-ink-3">You can change these any time.</p>
      </footer>
    </div>
  );
}
