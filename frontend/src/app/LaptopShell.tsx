import { useEffect, useState, type MouseEvent, type ReactNode } from "react";
import { HeartHandshake, MessagesSquare, Route, Search, Settings, Users } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { ForYouBell } from "./ForYouBell";
import { go, navigate } from "./navigation";
import { invalidate, load, peek, prefetch, register } from "./screenCache";

export type Member = { id: string; name: string; role: string | null; is_dependent: boolean };
export type Family = { me: { person_id: string; name: string; admin: boolean; household_name?: string | null; timezone?: string | null }; people: Member[] };
type GraphNode = { data: { id: string; name?: string; role?: string | null; is_dependent?: boolean; type: string } };

// Mounted shells re-read the family when someone edits it.
const subscribers = new Set<(client: Api) => void>();

/** Drop the cached family for this client and tell every mounted shell to read it again. */
export function refreshFamily(client: Api) {
  invalidate(client, "family");
  subscribers.forEach((notify) => notify(client));
}

/** The signed-in member and everyone in the household, shared by the title bar and the sidebar. */
export function loadFamily(client: Api): Promise<Family> {
  return Promise.all([
    client.get<Family["me"]>("/me"),
    client.get<{ nodes: GraphNode[] }>("/household/graph"),
  ]).then(([me, graph]) => ({
    me,
    people: graph.nodes
      .filter((node) => node.data.type === "Person")
      .map(({ data }) => ({ id: data.id, name: data.name ?? data.id, role: data.role ?? null, is_dependent: Boolean(data.is_dependent) })),
  }));
}
register("family", loadFamily);

export function useFamily(client: Api = api): Family | null {
  const [family, setFamily] = useState<Family | null>(() => peek<Family>(client, "family") ?? null);
  useEffect(() => {
    let active = true;
    const read = () => load(client, "family", loadFamily).then((value) => { if (active) setFamily(value); }, () => undefined);
    const changed = (which: Api) => { if (which === client) void read(); };
    subscribers.add(changed);
    void read();
    return () => { active = false; subscribers.delete(changed); };
  }, [client]);
  return family;
}

export function Face({ name, fixed, className }: { name: string; fixed?: boolean; className?: string }) {
  return (
    <Avatar className={cn("size-7 border border-line-strong", className)}>
      <AvatarFallback
        className={cn("text-caption font-medium", fixed ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

/** A real link (middle-click and keyboard work) that moves inside the app on a plain click. */
function AppLink({ to, current, children, prefetchKeys, client }: { to: string; current: boolean; children: ReactNode; prefetchKeys?: string[]; client?: Api }) {
  const warm = () => { if (prefetchKeys && client) prefetch(client, prefetchKeys); };
  const follow = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(to);
  };
  return (
    <a
      href={to}
      onClick={follow}
      onPointerEnter={warm}
      onFocus={warm}
      aria-current={current ? "page" : undefined}
      className={cn(
        "flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-body",
        current ? "bg-raised text-ink" : "text-ink-2 hover:bg-raised/60 hover:text-ink",
      )}
    >
      {children}
    </a>
  );
}

const NAV = [
  { icon: MessagesSquare, label: "Family thread", to: "/app", prefetchKeys: ["thread"] },
  { icon: Route, label: "Fixes", to: "/app/fixes", prefetchKeys: ["fixes"] },
  { icon: HeartHandshake, label: "Who covered", to: "/app/covered", prefetchKeys: ["covered"] },
  { icon: Search, label: "Explore", to: "/app/explore", prefetchKeys: undefined },
];

export function Sidebar({ active = "Family thread", client = api }: { active?: string; client?: Api }) {
  const family = useFamily(client);
  return (
    <aside className="hidden min-h-0 flex-col border-r border-line px-3 py-4 md:flex">
      <nav className="flex flex-col gap-0.5" aria-label="Main">
        {NAV.map(({ icon: Icon, label, to, prefetchKeys }) => (
          <AppLink key={label} to={to} current={label === active} prefetchKeys={prefetchKeys} client={client}>
            <Icon className="size-4" strokeWidth={1.75} />
            {label}
          </AppLink>
        ))}
      </nav>

      <p id="people-heading" className="mt-7 px-2.5 text-caption text-ink-3">People</p>
      <ul aria-labelledby="people-heading" className="mt-1.5 flex min-h-0 flex-col gap-0.5 overflow-y-auto">
        {family?.people.map((p) => {
          const you = p.id === family.me.person_id;
          return (
            <li key={p.id} className="flex items-center gap-2.5 rounded-lg px-2.5 py-1.5">
              <Face name={p.name} />
              <span className="min-w-0">
                <span className="block text-body text-ink">{p.name}</span>
                {(p.role || you) && (
                  <span className="block truncate text-caption text-ink-3">
                    {you ? (p.role ? `${p.role}, you` : "You") : p.role}
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ul>

      <div className="mt-auto flex flex-col gap-0.5 border-t border-line pt-3">
        {family?.me.admin && (
          <AppLink to="/app/family" current={active === "Family"} prefetchKeys={["family"]} client={client}>
            <Users className="size-4" strokeWidth={1.75} />
            Family
            <span className="ml-auto text-caption text-ink-3">Admin</span>
          </AppLink>
        )}
        <AppLink to="/app/settings" current={active === "Settings"} prefetchKeys={["settings"]} client={client}>
          <Settings className="size-4" strokeWidth={1.75} />
          Settings
        </AppLink>
      </div>
    </aside>
  );
}

/** The laptop window: title bar, sidebar and the current view. Below 768px the sidebar steps aside. */
export function LaptopShell({
  active,
  client = api,
  mainClassName,
  crumb,
  badge,
  aside,
  children,
}: {
  active: string;
  client?: Api;
  mainClassName?: string;
  /** Replaces the plain current-view name, e.g. "Fixes / <one fix>". */
  crumb?: ReactNode;
  badge?: ReactNode;
  /** A third column from 1280px, such as the graph pane. */
  aside?: ReactNode;
  children: ReactNode;
}) {
  const family = useFamily(client);
  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 text-body">
        <a href="/app" aria-label="Family thread" className="rounded-md">
          <LogoMark className="size-[1.375rem] text-ink" />
        </a>
        <span className="truncate text-ink-3">{family?.me.household_name || "Our family"}</span>
        <span className="text-ink-3">/</span>
        {crumb ?? <span className="text-ink">{active}</span>}
        <span className="ml-auto flex items-center gap-3">
          {badge}
          <ForYouBell client={client} />
          {family && (
            <a href="/app/profile" aria-label="You" onClick={(event) => go(event, "/app/profile")} className="-m-2 grid size-11 place-items-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ink/70">
              <Face name={family.me.name} className="size-7" />
            </a>
          )}
        </span>
      </header>
      <div
        className={cn(
          "grid min-h-0 flex-1 md:grid-cols-[14rem_minmax(0,1fr)]",
          aside ? "xl:grid-cols-[15rem_minmax(0,1fr)_23rem]" : "xl:grid-cols-[15rem_minmax(0,1fr)]",
        )}
      >
        <Sidebar active={active} client={client} />
        <main className={cn("min-h-0", mainClassName)}>{children}</main>
        {aside}
      </div>
    </div>
  );
}

/** A laptop page section: what it is on the left, with an optional action, and its contents beside it. */
export function Section({ title, about, action, children }: { title: string; about: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="grid grid-cols-1 gap-4 border-t border-line py-8 lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-10">
      <div>
        <h2 className="text-body font-semibold tracking-[-0.01em] text-ink">{title}</h2>
        <p className="mt-1 text-caption leading-relaxed text-ink-3">{about}</p>
        {action && <div className="mt-3">{action}</div>}
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}
