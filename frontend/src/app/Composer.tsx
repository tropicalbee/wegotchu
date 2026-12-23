import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUp } from "lucide-react";
import { Button } from "@/components/ui/button";

/** A question chip sends at once; a change chip starts the sentence, since a fix needs the new time. */
export type Chip = { label: string; send: boolean; text: string };

/** Chip wording is UI copy; the one name in it comes from the household, never a constant. */
export function chipsFor(people: { person_id: string; name: string }[], viewerId?: string): Chip[] {
  const other = people.find((person) => person.person_id !== viewerId);
  return [
    { label: "Running late", send: false, text: "I’m running late, till " },
    { label: "What’s my day?", send: true, text: "What’s my day?" },
    ...(other ? [{ label: `Why not ${other.name}?`, send: true, text: `Why not ${other.name}?` }] : []),
    { label: "Who has pickup?", send: true, text: "Who has pickup?" },
  ];
}
/** A message to put in the box, such as a thank-you. A new `id` replaces the text; nothing is sent. */
export type Draft = { id: number; text: string };

export function Composer({ send, pending, offline, chips, draft }: { send: (text: string) => Promise<void>; pending: boolean; offline: boolean; chips: Chip[]; draft?: Draft | null }) {
  const [text, setText] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const [tall, setTall] = useState(false);
  const [width, setWidth] = useState(0);
  // A narrower or wider box wraps differently, as on rotation.
  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWidth(box.current!.clientWidth));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);
  // One line is 24px; the box grows with its text to five (120px), then scrolls.
  useLayoutEffect(() => {
    const element = box.current!;
    const frame = element.parentElement!;
    // Held still while the box is emptied to be measured, so the log above does not jump.
    frame.style.height = `${frame.offsetHeight}px`;
    const before = element.style.height;
    element.style.height = "";
    const height = element.scrollHeight;
    const grown = height > 28;
    setTall(grown);
    if (!grown) { frame.style.height = ""; return; }
    // Restore the old height and force a layout, so the change animates.
    element.style.height = before;
    void element.offsetHeight;
    element.style.height = `${Math.min(height, 120)}px`;
    frame.style.height = "";
  }, [text, width]);
  const submit = () => { if (text.trim() && !pending && !offline) { const message = text; setText(""); void send(message); } };
  const fill = (value: string) => {
    setText(value);
    requestAnimationFrame(() => { const el = box.current; if (el) { el.focus(); el.setSelectionRange(value.length, value.length); } });
  };
  const choose = (chip: Chip) => {
    if (chip.send) { void send(chip.text); return; }
    fill(chip.text);
  };
  const draftId = draft?.id;
  // Keyed on the id alone, so a re-render with the same draft never overwrites what the person typed since.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (draft) fill(draft.text); }, [draftId]);
  return <footer className="shrink-0 px-3 pt-1 pb-[max(1rem,env(safe-area-inset-bottom))]">
    <div className="-mx-3 flex gap-2 overflow-x-auto px-3 py-1.5 mb-1 [scrollbar-width:none]">
      {chips.map((chip) => <button key={chip.label} type="button" disabled={pending || offline} onClick={() => choose(chip)} className="h-[2.125rem] shrink-0 rounded-full border border-line-strong px-3.5 text-[0.8125rem] text-ink-2 transition-colors hover:bg-raised hover:text-ink active:bg-raised disabled:pointer-events-none disabled:opacity-40 relative after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']">{chip.label}</button>)}
    </div>
    <form className="relative flex items-end" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <label htmlFor="say" className="sr-only">Message the family</label>
      <div onClick={() => box.current?.focus()} className={`flex min-h-11 min-w-0 flex-1 items-center border border-line-strong bg-paper py-[9px] pr-12 pl-4 focus-within:border-ink-2 ${tall ? "rounded-[1.375rem]" : "rounded-full"}`}>
        <textarea ref={box} id="say" rows={1} maxLength={500} value={text} onChange={(event) => setText(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); submit(); } }} placeholder="Message the family" className="block w-full resize-none bg-transparent text-[1rem] leading-6 text-ink transition-[height] duration-100 placeholder:text-ink-3 focus-visible:outline-none motion-reduce:transition-none [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" />
      </div>
      <Button type="submit" size="icon" aria-label={pending ? "Sending" : "Send"} disabled={pending || offline || !text.trim()} className="absolute right-1.5 bottom-1.5 size-8 rounded-full active:opacity-85 after:absolute after:-inset-1.5 after:content-['']"><ArrowUp className="size-4" strokeWidth={2.5} /></Button>
    </form>
  </footer>;
}
