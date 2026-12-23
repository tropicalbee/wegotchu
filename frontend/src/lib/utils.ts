import { type ClassValue, clsx } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// The app's own size names (index.css), so a later class still replaces an earlier one.
const twMerge = extendTailwindMerge({
  extend: { theme: { text: ["badge", "caption", "body", "field", "title", "heading"], spacing: ["control", "control-sm"] } },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
