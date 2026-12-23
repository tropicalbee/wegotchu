export type Reach = "computer" | "home" | "anywhere";

/** How far a link to this address can travel: this computer, the home network, or anywhere. */
export function reach(hostname: string): Reach {
  const host = hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");
  if (host === "localhost" || host.endsWith(".localhost") || host === "::1" || host.startsWith("127.")) return "computer";
  // IPv6 unique local and link local.
  if (host.includes(":")) return /^(f[cd]|fe[89ab])/.test(host) ? "home" : "anywhere";
  if (/^(10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.)\d/.test(host)) return "home";
  return host.endsWith(".local") || !host.includes(".") ? "home" : "anywhere";
}

export function reachLine(hostname: string): string | null {
  const far = reach(hostname);
  if (far === "computer") return "This link works only on this computer.";
  return far === "home" ? "This link works only on your home Wi-Fi. For family who live elsewhere, see the setup guide." : null;
}
