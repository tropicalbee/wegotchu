import { useCallback, useEffect, useState } from "react";
import { CalendarCheck, Laptop, Link2, Lock, NotebookPen, RefreshCw, Smartphone } from "lucide-react";
import api, { type Api } from "./api";
import { refreshFamily } from "./LaptopShell";
import { navigate } from "./navigation";
import { register } from "./screenCache";
import { useOnboarding } from "./useOnboarding";
import { COPY_FAILED, copyText } from "./copy";

type Me = { person_id: string; name: string; admin: boolean; household_name?: string | null };
export type CalendarLink = { connected: boolean; host: string | null; last_synced_at: string | null; last_error: string | null };
export type Device = { id: string; created_at: string; last_used_at: string; current: boolean };
type Settings = {
  me: Me; role: string | null; link: CalendarLink; notes: number;
  google: { configured: boolean; connected: boolean }; devices: Device[];
};
type GraphNode = { data: { id: string; type: string; role?: string | null } };

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "";
  const minutes = Math.round((now - Date.parse(iso)) / 60000);
  if (!Number.isFinite(minutes)) return "";
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** Everything Settings shows, read from the member's own routes. */
export async function loadSettings(client: Api): Promise<Settings> {
  const [me, graph, link, notes, google, devices] = await Promise.all([
    client.get<Me>("/me"),
    client.get<{ nodes: GraphNode[] }>("/household/graph"),
    client.get<CalendarLink>("/me/calendar-link"),
    client.get<{ notes: unknown[] }>("/me/notes"),
    client.get<{ configured: boolean; connected: boolean }>("/google/status"),
    client.get<Device[]>("/me/devices"),
  ]);
  const role = graph.nodes.find((node) => node.data.type === "Person" && node.data.id === me.person_id)?.data.role ?? null;
  return { me, role, link, notes: notes.notes.length, google, devices };
}
register("settings", loadSettings as (client: Api) => Promise<unknown>);

/** Everything Settings shows, plus the actions behind each row. */
export function useSettings(client: Api = api) {
  const load = useCallback(() => loadSettings(client), [client]);
  const state = useOnboarding(load, { key: "settings", client });
  // Opening Settings re-reads the family so a renamed person shows in the sidebar.
  useEffect(() => { refreshFamily(client); }, [client]);
  const [flash, setFlash] = useState<Record<string, string>>({});
  const flashFor = (key: string, text: string) => {
    setFlash((old) => ({ ...old, [key]: text }));
    window.setTimeout(() => setFlash((old) => ({ ...old, [key]: "" })), 2500);
  };

  // The text a copy button could not copy, shown under its row for selecting by hand.
  const [uncopied, setUncopied] = useState<Record<string, string>>({});
  const copy = async (key: string, text: string, done: string) => {
    const ok = await copyText(text);
    setUncopied((old) => ({ ...old, [key]: ok ? "" : text }));
    if (ok) flashFor(key, done);
    else state.setErrors((old) => ({ ...old, [key]: COPY_FAILED }));
  };

  const connectGoogle = () => state.action("google", async () => {
    const { auth_url } = await client.get<{ auth_url: string }>("/google/connect");
    window.location.assign(auth_url);
  });
  const disconnectGoogle = () => state.action("google", async () => {
    await client.remove("/google/connection");
    state.setData((old) => old && { ...old, google: { ...old.google, connected: false } });
  });
  /** A fresh subscribe link each time; making one replaces the previous link. */
  const copyFeed = () => state.action("feed", async () => {
    const { url } = await client.post<{ url: string }>("/me/calendar-feed", {});
    await copy("feed", url, "Copied");
  });
  const signOutDevice = (id: string) => state.action(`device:${id}`, async () => {
    await client.remove(`/me/devices/${encodeURIComponent(id)}`);
    state.setData((old) => old && { ...old, devices: old.devices.filter((d) => d.id !== id) });
  });
  const deviceLink = () => state.action("device-link", async () => {
    const reply = await client.post<{ url: string; expires_at: string }>("/me/device-link", {});
    const link = new URL(reply.url, window.location.origin).toString();
    await copy("device-link", link, "Link copied, works for 15 minutes");
  });
  const leave = () => state.action("sign-out", async () => {
    await client.signOut();
    navigate("/app/signed-out");
  });
  const [asking, setAsking] = useState(false);
  const signOut = async () => { if (state.data?.me.admin) setAsking(true); else await leave(); };
  return { ...state, flash, uncopied, connectGoogle, disconnectGoogle, copyFeed, signOutDevice, deviceLink, signOut, asking, stay: () => setAsking(false), leave: () => { setAsking(false); void leave(); } };
}

export type SettingsRow = {
  icon: typeof Link2; label: string; hint?: string; value?: string; action?: string; quiet?: boolean;
  onClick?: () => unknown; busy?: boolean; selectable?: string;
};
export type SettingsGroup = { title: string; about: string; rows: SettingsRow[] };

/** The same groups on a phone and a laptop: your calendar in, fixes out, your agent, where you're signed in. */
export function settingsGroups(view: ReturnType<typeof useSettings>): SettingsGroup[] {
  const data = view.data;
  if (!data) return [];
  const { link, google } = data;
  const linkHint = link.connected
    ? link.last_error ? `Last sync failed: ${link.last_error}` : link.last_synced_at ? `${link.host ?? "Calendar link"}, synced ${ago(link.last_synced_at)}` : link.host ?? "Linked"
    : "Not linked yet";
  return [
    { title: "Your calendar", about: "Where wegotchu reads your plans from. It checks the link every hour.", rows: [
      { icon: CalendarCheck, label: "Your calendar", hint: linkHint, onClick: () => navigate("/app/my-calendar") },
    ] },
    { title: "Send fixes back", about: "Approved fixes show up in the calendar you already use. Your plans only change after everyone affected approves.", rows: [
      ...(google.configured ? [google.connected
        ? { icon: RefreshCw, label: "Google Calendar", hint: view.errors.google || "Connected", action: "Disconnect", quiet: true, onClick: view.disconnectGoogle, busy: view.pending.google }
        : { icon: RefreshCw, label: "Google Calendar", hint: view.errors.google || "Fixes appear in a wegotchu calendar", action: "Connect", onClick: view.connectGoogle, busy: view.pending.google }] : []),
      { icon: CalendarCheck, label: "Subscribe link", hint: view.errors.feed || "For Apple, Google or Outlook calendars", action: view.flash.feed || "Copy link", onClick: view.copyFeed, busy: view.pending.feed, selectable: view.uncopied.feed },
    ] },
    { title: "Your agent", about: "Only your agent reads these. Your family sees its yes, no or counter.", rows: [
      { icon: NotebookPen, label: "Private notes", value: String(data.notes), onClick: () => navigate("/app/notes?from=settings") },
      { icon: Lock, label: "What can change if it clashes", onClick: () => navigate("/app/understood?from=settings") },
    ] },
    { title: "Signed in", about: "Signing one out leaves your others working.", rows: data.devices.map((device) => device.current
      ? { icon: Laptop, label: "This device", hint: `Signed in ${ago(device.created_at)}, in use now` }
      : { icon: Smartphone, label: `Signed in ${ago(device.created_at)}`, hint: `Last used ${ago(device.last_used_at)}`, action: "Sign out", quiet: true, onClick: () => view.signOutDevice(device.id), busy: view.pending[`device:${device.id}`] }) },
  ];
}
