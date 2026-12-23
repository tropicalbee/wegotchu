import { useEffect, useState } from "react";
import { Bell } from "lucide-react";
import api, { type Api } from "./api";
import { chime } from "./chime";
import { ForYouSheet } from "./ForYouSheet";
import { useLayout } from "./layout";
import { sendToThread } from "./threadIntent";
import { useForYou } from "./useForYou";

/** The bell and its "For you" sheet: the one place that opens it. */
export function ForYouBell({ client = api }: { client?: Api }) {
  const { forYou, status, retry, arrived } = useForYou(client);
  const [open, setOpen] = useState(false);
  const layout = useLayout();
  const { count } = forYou;
  useEffect(() => { if (arrived) chime(); }, [arrived?.key]);
  return <>
    <button type="button" data-foryou-toggle aria-expanded={open} aria-label={count ? `For you, ${count} ${count === 1 ? "needs" : "need"} you` : "For you"} onClick={() => setOpen((value) => !value)} className="relative grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink outline-none focus-visible:ring-2 focus-visible:ring-ink/70 after:absolute after:-inset-1 after:content-['']">
      {/* A new key restarts the swing. */}
      <Bell key={arrived?.key} aria-hidden className={arrived ? "size-4 origin-top motion-safe:animate-[bell-swing_600ms_ease-in-out]" : "size-4"} strokeWidth={1.75} />
      {count > 0 && <span aria-hidden className="num absolute -top-0.5 -right-0.5 grid h-[1.125rem] min-w-[1.125rem] place-items-center rounded-full bg-ink px-1 text-badge font-semibold text-paper ring-2 ring-paper">{count > 9 ? "9+" : count}</span>}
    </button>
    <span role="status" className="sr-only">{arrived && <span key={arrived.key}>{arrived.title}</span>}</span>
    {open && <ForYouSheet
      forYou={forYou}
      status={status}
      retry={retry}
      placement={layout === "phone" ? "screen" : "panel"}
      onClose={() => setOpen(false)}
      onOpenPlan={(plan) => { setOpen(false); sendToThread({ plan }, client); }}
      onThank={(say) => { setOpen(false); sendToThread({ say }, client); }}
    />}
  </>;
}
