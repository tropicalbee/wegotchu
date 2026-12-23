import { useEffect, useRef, type ReactNode } from "react";
import { Dialog } from "radix-ui";

let open = 0;
// True while our own back() is on its way: its popstate must not close a sheet.
let backing = false;

function stepBack() {
  if (open || backing || !window.history.state?.sheet) return;
  backing = true;
  // Added before any sheet that opens meanwhile, so it restores the entry before that sheet looks.
  window.addEventListener("popstate", () => {
    backing = false;
    if (open) window.history.pushState({ sheet: true }, "");
  }, { once: true });
  window.history.back();
}

/** The phone's Back closes the sheet and stays on the screen: an open sheet holds one history entry. */
export function useBackClose(onClose: () => void) {
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const path = window.location.pathname;
    open += 1;
    // A sheet that replaces another takes over its entry.
    if (!window.history.state?.sheet) window.history.pushState({ sheet: true }, "");
    const back = () => { if (window.location.pathname === path && !window.history.state?.sheet) close.current(); };
    window.addEventListener("popstate", back);
    return () => {
      window.removeEventListener("popstate", back);
      open -= 1;
      // Later, so a sheet opening in the same render keeps the entry; a navigation leaves it behind.
      queueMicrotask(stepBack);
    };
  }, []);
}

export function Sheet({ title, description, onClose, children }: { title: string; description?: string; onClose: () => void; children: ReactNode }) {
  const opener = useRef(document.activeElement as HTMLElement | null);
  useBackClose(onClose);
  return <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-20 bg-paper/70" />
      <div className="fixed inset-0 z-20 flex items-end justify-center pointer-events-none">
        <Dialog.Content onCloseAutoFocus={(event) => { event.preventDefault(); opener.current?.focus(); }} className="relative w-full max-w-[30rem] rounded-t-3xl border-t border-line-strong bg-pane px-5 pt-3 pb-[max(1.25rem,env(safe-area-inset-bottom))] pointer-events-auto">
          <Dialog.Title className="sr-only">{title}</Dialog.Title>
          <Dialog.Description className="sr-only">{description ?? title}</Dialog.Description>
          {children}
        </Dialog.Content>
      </div>
    </Dialog.Portal>
  </Dialog.Root>;
}
