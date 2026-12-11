import { useRef, type ReactNode } from "react";
import { Dialog } from "radix-ui";

export function Sheet({ title, description, onClose, children }: { title: string; description?: string; onClose: () => void; children: ReactNode }) {
  const opener = useRef(document.activeElement as HTMLElement | null);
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
