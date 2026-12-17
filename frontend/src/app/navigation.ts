export function navigate(path: string) {
  window.history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export type Origin = "/app/settings" | "/app/my-calendar";

/** Where this onboarding screen was opened from, or null in the first-run flow. */
export function returnTo(): Origin | null {
  const from = new URLSearchParams(window.location.search).get("from");
  return from === "settings" ? "/app/settings" : from === "my-calendar" ? "/app/my-calendar" : null;
}

/** True when this onboarding screen was opened from Settings instead of the first-run flow. */
export function fromSettings(): boolean {
  return returnTo() === "/app/settings";
}

/** Keeps the Settings or Your calendar origin on the next onboarding screen. */
export function keepOrigin(path: string): string {
  const from = new URLSearchParams(window.location.search).get("from");
  return returnTo() ? `${path}?from=${from}` : path;
}
