export const COPY_FAILED = "Couldn’t copy. Press and hold to select it.";

/** Put `text` on the clipboard; false when the browser will not. Works on plain http, where `navigator.clipboard` is missing. */
export async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    try { await navigator.clipboard.writeText(text); return true; } catch { /* Try the older way. */ }
  }
  const before = document.activeElement as HTMLElement | null;
  const area = document.createElement("textarea");
  area.value = text;
  area.readOnly = true;
  area.style.cssText = "position:fixed;top:0;opacity:0";
  // Inside an open dialog, or its focus trap takes the selection back.
  (before?.closest("[role=dialog]") ?? document.body).append(area);
  area.focus();
  area.setSelectionRange(0, text.length);
  let copied = false;
  try { copied = document.execCommand("copy"); } catch { /* Stays false. */ }
  area.remove();
  before?.focus();
  return copied;
}
