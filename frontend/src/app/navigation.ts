export function navigate(path: string) {
  window.history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** True when this onboarding screen was opened from Settings instead of the first-run flow. */
export function fromSettings(): boolean {
  return new URLSearchParams(window.location.search).get("from") === "settings";
}

/** Keeps the Settings origin on the next onboarding screen. */
export function keepOrigin(path: string): string {
  return fromSettings() ? `${path}?from=settings` : path;
}
