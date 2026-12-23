import type { MouseEvent } from "react";

export function navigate(path: string) {
  window.history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** Plain left click navigates in place; modified or non-left clicks keep the browser's default. */
export function go(event: MouseEvent<HTMLAnchorElement>, to: string) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  navigate(to);
}

export type Origin = "/app/settings" | "/app/my-calendar" | "/app/family";

/** Where this onboarding screen was opened from, or null in the first-run flow. */
export function returnTo(): Origin | null {
  const from = new URLSearchParams(window.location.search).get("from");
  return from === "settings" ? "/app/settings" : from === "my-calendar" ? "/app/my-calendar" : from === "family" ? "/app/family" : null;
}

/** True when this onboarding screen was opened from Settings instead of the first-run flow. */
export function fromSettings(): boolean {
  return returnTo() === "/app/settings";
}

/** Keeps the origin on the next onboarding screen. */
export function keepOrigin(path: string): string {
  const from = new URLSearchParams(window.location.search).get("from");
  return returnTo() ? `${path}?from=${from}` : path;
}
