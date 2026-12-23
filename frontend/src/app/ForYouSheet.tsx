import { useRef, type ReactNode } from "react";
import { Dialog } from "radix-ui";
import { Bell, Check, MessageSquare, X } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { ForYou, ForYouNote } from "./forYou";
import { Face } from "./ThreadBubbles";

const FOCUS = "outline-none focus-visible:ring-2 focus-visible:ring-ink/70";

/** Scroll the thread to a plan card; does nothing when that run is not loaded. */
export function scrollToPlan(planId: string) {
  const behavior = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  document.getElementById(`plan-${planId}`)?.scrollIntoView?.({ behavior, block: "center" });
}

const bellLabel = (count: number) => (count ? `For you, ${count} ${count === 1 ? "needs" : "need"} you` : "For you");
const countText = (count: number) => (count > 9 ? "9+" : String(count));

export function BellButton({ count, onClick, expanded }: { count: number; onClick: () => void; expanded?: boolean }) {
  return (
    <button type="button" aria-label={bellLabel(count)} aria-expanded={expanded} onClick={onClick} className={`relative grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink ${FOCUS}`}>
      <Bell aria-hidden className="size-4" strokeWidth={1.75} />
      {count > 0 && <span aria-hidden className="num absolute -top-0.5 -right-0.5 grid h-[1.125rem] min-w-[1.125rem] place-items-center rounded-full bg-ink px-1 text-[0.6875rem] font-semibold text-paper ring-2 ring-paper">{countText(count)}</span>}
    </button>
  );
}

/** The laptop sidebar's entry: it opens the panel, so it is a button, not a route. */
export function ForYouNavButton({ count, open, onOpen }: { count: number; open: boolean; onOpen: () => void }) {
  return (
    <button type="button" data-foryou-toggle aria-expanded={open} aria-label={bellLabel(count)} onClick={onOpen} className={cn("flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[0.875rem]", open ? "bg-raised text-ink" : count ? "text-ink hover:bg-raised/60" : "text-ink-2 hover:bg-raised/60 hover:text-ink", FOCUS)}>
      <Bell className="size-4" strokeWidth={1.75} />
      For you
      {count > 0 && <span aria-hidden className="num ml-auto grid h-5 min-w-5 place-items-center rounded-full bg-ink px-1.5 text-[0.6875rem] font-semibold text-paper">{countText(count)}</span>}
    </button>
  );
}

function NoteCard({ note, needs, onOpenPlan, onThank }: { note: ForYouNote; needs: boolean; onOpenPlan: (planId: string) => void; onThank: (draft: string) => void }) {
  const id = `note-${note.key.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
  return (
    <li className="relative rounded-[1.375rem] border border-line bg-pane">
      <button type="button" aria-labelledby={`${id}-t ${id}-b${note.when ? ` ${id}-w` : ""}`} onClick={() => onOpenPlan(note.plan_id)} className={`absolute inset-0 rounded-[1.375rem] hover:bg-raised/50 active:bg-raised ${FOCUS} focus-visible:ring-inset`} />
      <div className="pointer-events-none relative flex gap-3 px-3.5 py-3">
        <span className="relative size-10 shrink-0 self-start">
          <Face name={note.who} className="size-10" />
          {note.covered && <span data-testid="covered" aria-hidden className="absolute -right-1 -bottom-1 grid size-[1.125rem] place-items-center rounded-full bg-fix text-paper ring-2 ring-pane"><Check className="size-3" strokeWidth={3} /></span>}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-3">
            <p id={`${id}-t`} className="min-w-0 flex-1 text-[0.9375rem] leading-snug font-semibold text-ink">{note.title}</p>
            {note.when && <span id={`${id}-w`} className={`shrink-0 text-[0.8125rem] ${needs ? "text-ink" : "text-ink-2"}`}>{note.when.by ? <>by <span className="num">{note.when.text}</span></> : note.when.text}</span>}
          </div>
          <p id={`${id}-b`} className="mt-0.5 text-[0.9375rem] leading-snug text-ink-2 [text-wrap:pretty]">{note.body}</p>
          {note.thanks && <button type="button" aria-describedby={`${id}-t`} onClick={() => onThank(note.thanks as string)} className={`pointer-events-auto relative mt-2.5 inline-flex h-10 items-center gap-1.5 rounded-full border border-line-strong px-4 text-[0.8125rem] font-medium text-ink hover:bg-raised ${FOCUS}`}><MessageSquare aria-hidden className="size-3.5" strokeWidth={1.75} />Say thanks</button>}
        </div>
      </div>
    </li>
  );
}

function Group({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section className="mt-5">
      <h3 className="mb-2 px-2 text-[0.9375rem] font-semibold text-ink">{label}</h3>
      {children}
    </section>
  );
}

type SheetProps = {
  forYou: ForYou;
  status: "loading" | "ready" | "error";
  retry: () => unknown;
  placement: "screen" | "panel";
  onClose: () => void;
  onOpenPlan: (planId: string) => void;
  onThank: (draft: string) => void;
};

/** "For you": its own screen over the thread on a phone, a solid panel at the right edge on a laptop. */
export function ForYouSheet({ forYou, status, retry, placement, onClose, onOpenPlan, onThank }: SheetProps) {
  const opener = useRef(document.activeElement as HTMLElement | null);
  const panel = placement === "panel";
  const list = (notes: ForYouNote[], needs: boolean) => <ul className="flex flex-col gap-2">{notes.map((note) => <NoteCard key={note.key} note={note} needs={needs} onOpenPlan={onOpenPlan} onThank={onThank} />)}</ul>;
  return (
    <Dialog.Root open modal={!panel} onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Content
          aria-describedby={undefined}
          // The sidebar button toggles the panel itself; letting this close it too would reopen it.
          onInteractOutside={(event) => { if ((event.target as Element).closest("[data-foryou-toggle]")) event.preventDefault(); }}
          // Focus falls to the body when it was inside; anywhere else the person has already moved on.
          onCloseAutoFocus={(event) => { event.preventDefault(); if (document.activeElement === document.body) opener.current?.focus(); }}
          className={panel
            ? "fixed top-12 right-0 bottom-0 z-10 flex w-[24.5rem] flex-col border-l border-line bg-paper px-3 pt-3 pb-4"
            : "fixed inset-0 z-50 mx-auto flex max-w-[30rem] flex-col bg-paper px-3 pt-[max(0.75rem,env(safe-area-inset-top))] pb-[max(1rem,env(safe-area-inset-bottom))]"}
        >
          <header className="flex items-center px-2">
            <Dialog.Title className={panel ? "text-[1.25rem] font-semibold tracking-[-0.015em] text-ink" : "text-[1.625rem] font-semibold tracking-[-0.02em] text-ink"}>For you</Dialog.Title>
            <Dialog.Close aria-label="Close" className={`ml-auto grid ${panel ? "size-9" : "size-10"} place-items-center rounded-full border border-line-strong bg-pane text-ink hover:bg-raised ${FOCUS}`}><X aria-hidden className="size-4" strokeWidth={2.25} /></Dialog.Close>
          </header>
          <div className="min-h-0 flex-1 overflow-y-auto [scrollbar-width:none]">
            {status === "loading" ? (
              <div role="status" aria-busy="true" aria-label="Loading" className="mt-5 flex flex-col gap-2">
                {[0, 1, 2].map((index) => <Skeleton key={index} className="h-[4.75rem] rounded-[1.375rem]" />)}
              </div>
            ) : status === "error" ? (
              <div className="mt-5 px-2">
                <p className="text-[0.9375rem] text-ink-2">Can’t load this right now.</p>
                <button type="button" onClick={() => void retry()} className={`mt-3 h-10 rounded-full border border-line-strong px-4 text-[0.875rem] text-ink hover:bg-raised ${FOCUS}`}>Try again</button>
              </div>
            ) : <>
              <Group label="Needs you">
                {forYou.needs.length ? list(forYou.needs, true) : <p className="rounded-[1.375rem] border border-dashed border-line-strong px-4 py-3.5 text-[0.9375rem] leading-snug text-ink-2">Nothing right now. When someone could use a hand, it shows up here.</p>}
              </Group>
              {forYou.earlier.length > 0 && <Group label="Earlier">{list(forYou.earlier, false)}</Group>}
            </>}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
