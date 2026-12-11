import { useState } from "react";
import { ArrowUp } from "lucide-react";
import { Button } from "@/components/ui/button";

/** Chip wording is UI copy; the one name in it comes from the household, never a constant. */
export function chipsFor(people: { person_id: string; name: string }[], viewerId?: string): string[] {
  const other = people.find((person) => person.person_id !== viewerId);
  return ["Running late", "Can’t do pickup", ...(other ? [`Why not ${other.name}?`] : []), "Who has pickup?"];
}
export function Composer({ send, pending, offline, chips }: { send: (text: string) => Promise<void>; pending: boolean; offline: boolean; chips: string[] }) {
  const [text, setText] = useState("");
  const submit = () => { if (text.trim() && !pending && !offline) { const message = text; setText(""); void send(message); } };
  return <footer className="shrink-0 px-3 pt-1 pb-[max(1rem,env(safe-area-inset-bottom))]">
    <div className="-mx-3 flex gap-2 overflow-x-auto px-3 py-1.5 mb-1 [scrollbar-width:none]">
      {chips.map((chip) => <button key={chip} type="button" disabled={pending || offline} onClick={() => void send(chip)} className="h-[2.125rem] shrink-0 rounded-full border border-line-strong px-3.5 text-[0.8125rem] text-ink-2 transition-colors hover:bg-raised hover:text-ink active:bg-raised disabled:pointer-events-none disabled:opacity-40 relative after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']">{chip}</button>)}
    </div>
    <form className="relative flex items-center" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <label htmlFor="say" className="sr-only">Message the family</label>
      <textarea id="say" rows={1} maxLength={500} value={text} onChange={(event) => setText(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); submit(); } }} placeholder="Message the family" className="h-11 min-w-0 flex-1 resize-none rounded-full border border-line-strong bg-paper pr-12 pl-4 py-2 text-[1rem] text-ink placeholder:text-ink-3 disabled:opacity-50" />
      <Button type="submit" size="icon" aria-label={pending ? "Sending" : "Send"} disabled={pending || offline || !text.trim()} className="absolute right-1.5 size-8 rounded-full active:opacity-85 after:absolute after:-inset-1.5 after:content-['']"><ArrowUp className="size-4" strokeWidth={2.5} /></Button>
    </form>
  </footer>;
}
