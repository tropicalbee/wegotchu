import { useEffect, useRef, useState } from "react";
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
    <form className="relative flex items-center" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <label htmlFor="say" className="sr-only">Message the family</label>
      <textarea ref={box} id="say" rows={1} maxLength={500} value={text} onChange={(event) => setText(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); submit(); } }} placeholder="Message the family" className="h-11 min-w-0 flex-1 resize-none rounded-full border border-line-strong bg-paper pr-12 pl-4 py-2 text-[1rem] text-ink placeholder:text-ink-3 disabled:opacity-50" />
      <Button type="submit" size="icon" aria-label={pending ? "Sending" : "Send"} disabled={pending || offline || !text.trim()} className="absolute right-1.5 size-8 rounded-full active:opacity-85 after:absolute after:-inset-1.5 after:content-['']"><ArrowUp className="size-4" strokeWidth={2.5} /></Button>
    </form>
  </footer>;
}
