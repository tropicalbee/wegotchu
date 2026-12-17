import type { Api } from "./api";

/**
 * Memory-only cache of the last good data for each screen, per API client.
 * It never touches web storage, and it empties itself when the client's session changes
 * (sign-out, a 401, a different member joining), so one member's data cannot show for another.
 */
type Loader<T> = (client: Api) => Promise<T>;
type Entry = { value: unknown; at: number };
type Slot = { entries: Map<string, Entry>; flights: Map<string, Promise<unknown>>; generation: number };

const MAX_ENTRIES = 50;
const FRESH_MS = 30_000;
const IDLE_FALLBACK_MS = 200;

const slots = new WeakMap<Api, Slot>();
const wired = new WeakSet<Api>();
const loaders = new Map<string, Loader<unknown>>();

function slotFor(client: Api): Slot {
  if (!wired.has(client)) {
    wired.add(client);
    // Optional call: hand-made test stubs have no session events.
    client.onSessionChange?.(() => clear(client));
  }
  let slot = slots.get(client);
  if (!slot) {
    slot = { entries: new Map(), flights: new Map(), generation: 0 };
    slots.set(client, slot);
  }
  return slot;
}

function put(slot: Slot, key: string, value: unknown) {
  slot.entries.delete(key);
  slot.entries.set(key, { value, at: Date.now() });
  while (slot.entries.size > MAX_ENTRIES) {
    let oldest: string | null = null;
    let oldestAt = Infinity;
    for (const [name, entry] of slot.entries) if (entry.at < oldestAt) { oldest = name; oldestAt = entry.at; }
    if (oldest === null) break;
    slot.entries.delete(oldest);
  }
}

/** The last stored value for this screen, or undefined. Never starts a load. */
export function peek<T>(client: Api, key: string): T | undefined {
  return slotFor(client).entries.get(key)?.value as T | undefined;
}

/** Loads and stores a screen's data; a second call while one is in flight shares it. */
export function load<T>(client: Api, key: string, loader: Loader<T>): Promise<T> {
  const slot = slotFor(client);
  const running = slot.flights.get(key);
  if (running) return running as Promise<T>;
  const started = slot.generation;
  const flight: Promise<T> = Promise.resolve().then(() => loader(client)).then(
    (value) => {
      const current = slot.flights.get(key) === flight;
      if (current) slot.flights.delete(key);
      // A clear or invalidate while this was in flight means the result may belong to a past session.
      if (current && slot.generation === started) put(slot, key, value);
      return value;
    },
    (failure: unknown) => {
      if (slot.flights.get(key) === flight) slot.flights.delete(key);
      throw failure;
    },
  );
  slot.flights.set(key, flight);
  return flight;
}

/** Writes a value that a screen already has, without a refetch. */
export function store<T>(client: Api, key: string, value: T): void {
  put(slotFor(client), key, value);
}

export function invalidate(client: Api, key: string): void {
  const slot = slotFor(client);
  slot.entries.delete(key);
  slot.flights.delete(key);
}

export function clear(client: Api): void {
  const slot = slotFor(client);
  slot.entries.clear();
  slot.flights.clear();
  slot.generation += 1;
}

/** Tells prefetch how to load a screen's data. Registering a key twice replaces the loader. */
export function register(key: string, loader: Loader<unknown>): void {
  loaders.set(key, loader);
}

/** Warms likely next screens when the browser is idle. Never throws; unknown keys are ignored. */
export function prefetch(client: Api, keys: string[]): void {
  const run = () => {
    const slot = slotFor(client);
    for (const key of keys) {
      const loader = loaders.get(key);
      if (!loader || slot.flights.has(key)) continue;
      const entry = slot.entries.get(key);
      if (entry && Date.now() - entry.at < FRESH_MS) continue;
      load(client, key, loader).catch(() => undefined);
    }
  };
  try {
    if (typeof window !== "undefined" && typeof window.requestIdleCallback === "function") window.requestIdleCallback(run);
    else setTimeout(run, IDLE_FALLBACK_MS);
  } catch {
    // Prefetch is only a speed-up.
  }
}
