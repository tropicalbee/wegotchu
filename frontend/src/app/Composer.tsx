import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useThreadIntent } from "./threadIntent";

/** A question chip sends at once; a change chip starts the sentence, since a fix needs the new time. */
export type Chip = { label: string; send: boolean; text: string };

/** Chip wording is UI copy; the one name in it comes from the household, never a constant. */
export function chipsFor(people: { person_id: string; name: string }[], viewerId?: string): Chip[] {
  const other = people.find((person) => person.person_id !== viewerId);
  return [
    { label: "Running late", send: false, text: "@wegotchu I’m running late, till " },
    { label: "What’s my day?", send: true, text: "What’s my day?" },
    ...(other ? [{ label: `Why not ${other.name}?`, send: true, text: `Why not ${other.name}?` }] : []),
    { label: "Who has pickup?", send: true, text: "Who has pickup?" },
  ];
}
// "Running late, till" with no time would reach the family as chat, so it is held back.
const UNFINISHED = /\b(?:till|until)[\s.…]*$/i;
// shortcut: only the word being typed at the end of the box, read the caret if people mention mid-sentence.
const MENTION = /(?<=^|\s)@([a-z]*)$/i;
const CHIP = "h-control-sm shrink-0 rounded-full border border-line-strong px-3.5 text-caption text-ink-2 transition-colors hover:bg-raised hover:text-ink active:bg-raised disabled:pointer-events-none disabled:opacity-40 relative after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']";

export function Composer({ send, pending, offline, chips }: { send: (text: string) => Promise<unknown>; pending: boolean; offline: boolean; chips: Chip[] }) {
  const [text, setText] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const [tall, setTall] = useState(false);
  const [width, setWidth] = useState(0);
  const [held, setHeld] = useState(false);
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
  const submit = () => {
    if (!text.trim() || pending || offline) return;
    // Held once: the same words sent again go as they are.
    if (UNFINISHED.test(text) && !held) { setHeld(true); box.current?.focus(); return; }
    setHeld(false);
    const message = text;
    setText("");
    // A failed send gives the words back, unless something new is already typed.
    void (async () => { if ((await send(message)) === false) setText((now) => now || message); })();
  };
  const fill = (value: string) => {
    setText(value);
    setHeld(false);
    requestAnimationFrame(() => { const el = box.current; if (el) { el.focus(); el.setSelectionRange(value.length, value.length); } });
  };
  const choose = (chip: Chip) => {
    if (chip.send) { void send(chip.text); return; }
    fill(chip.text);
  };
  // A message asked for from elsewhere, such as a thank-you: it fills the box and is not sent.
  useThreadIntent("say", fill);
  const typed = MENTION.exec(text);
  const calling = typed && typed[1].length < "wegotchu".length && "wegotchu".startsWith(typed[1].toLowerCase()) ? typed : null;
  return <footer className="shrink-0 px-3 pt-1 pb-[max(1rem,env(safe-area-inset-bottom))]">
    <div className="-mx-3 flex gap-2 overflow-x-auto px-3 py-1.5 mb-1 [scrollbar-width:none]">
      {calling
        // Pressing it must not take the focus, or a phone would close its keyboard.
        ? <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => fill(`${text.slice(0, calling.index)}@wegotchu `)} className={CHIP}>@wegotchu</button>
        : chips.map((chip) => <button key={chip.label} type="button" disabled={pending || offline} onClick={() => choose(chip)} className={CHIP}>{chip.label}</button>)}
    </div>
    {/* Always mounted, so a screen reader hears the words arrive. */}
    <p id="say-hint" role="status" className={held ? "mb-1.5 px-4 text-caption text-ink-2" : undefined}>{held ? "Add the new time, like 18:15, or send it as it is." : null}</p>
    {text.length >= 450 && <p className="num mb-1 px-4 text-right text-caption text-ink-3">{500 - text.length} left</p>}
    <form className="relative flex items-end" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <label htmlFor="say" className="sr-only">Message the family</label>
      <div onClick={() => box.current?.focus()} className={`flex min-h-11 min-w-0 flex-1 items-center border border-line-strong bg-paper py-[9px] pr-12 pl-4 focus-within:border-ink-2 ${tall ? "rounded-[1.375rem]" : "rounded-full"}`}>
        <textarea ref={box} id="say" rows={1} maxLength={500} value={text} aria-describedby={held ? "say-hint" : undefined} onChange={(event) => { setText(event.target.value); setHeld(false); }} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); if (!event.repeat) submit(); } }} placeholder="Message the family" className="block w-full resize-none bg-transparent text-field leading-6 text-ink transition-[height] duration-100 placeholder:text-ink-3 focus-visible:outline-none motion-reduce:transition-none [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" />
      </div>
      <Button type="submit" size="icon" aria-label={pending ? "Sending" : "Send"} disabled={pending || offline || !text.trim()} className="absolute right-1.5 bottom-1.5 size-8 rounded-full active:opacity-85 after:absolute after:-inset-1.5 after:content-['']"><ArrowUp className="size-4" strokeWidth={2.5} /></Button>
    </form>
  </footer>;
}
