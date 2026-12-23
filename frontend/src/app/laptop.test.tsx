import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Explore } from "./Explore";
import { Sidebar } from "./LaptopShell";
import { WhoCovered } from "./WhoCovered";
import { ApiError, type Api } from "./api";

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];

const graph = {
  nodes: [
    { data: { id: "priya", name: "Priya", role: "Parent", is_dependent: false, type: "Person" } },
    { data: { id: "nikhil", name: "Nikhil", role: "Partner", is_dependent: false, type: "Person" } },
    { data: { id: "rohan", name: "Rohan", role: "Child", is_dependent: true, type: "Person" } },
    { data: { id: "c1", title: "Swim class", type: "Commitment" } },
  ],
  edges: [],
};

const presets = [
  { name: "Who carried the most", file: "load.cypher", cypher: "MATCH (p:Person) RETURN p.name AS name LIMIT 50", graph: "MATCH (p:Person) RETURN p LIMIT 50" },
  { name: "Every place", file: "places.cypher", cypher: "MATCH (l:Location) RETURN l.name AS place LIMIT 50", graph: null },
];

function answer(rows: Record<string, unknown>[], drawable = false) {
  return { columns: Object.keys(rows[0] ?? { name: 0 }), rows, truncated: false, ms: 3, drawable };
}

function client(options: { admin?: boolean; query?: (cypher: string) => Promise<unknown> } = {}) {
  const get = vi.fn(async (path: string) => {
    if (path === "/me") return { person_id: "priya", name: "Priya", admin: options.admin ?? true, household_name: "The Patels" };
    if (path === "/household/graph") return structuredClone(graph);
    if (path === "/query/presets") return structuredClone(presets);
    if (path === "/ledger") return {
      day: "2026-12-15", window_days: 28, half_life_days: 14,
      people: [
        { person_id: "nikhil", name: "Nikhil", load: 2.4, covered: 3, total: 4, overloaded: true },
        { person_id: "priya", name: "Priya", load: 0.5, covered: 1, total: 4, overloaded: false },
      ],
      history: [{ date: "2026-12-14", by: "Nikhil", by_id: "nikhil", for: "Priya", for_id: "priya", reason: "Priya's train is late" }],
    };
    throw new Error(`Unexpected route ${path}`);
  });
  const post = vi.fn(async (path: string, body: { cypher: string }) => {
    if (path === "/query") return options.query ? options.query(body.cypher) : answer([{ name: "Priya" }]);
    if (path === "/query/viz-ticket") return { url: "http://api.test/query/viz/ticket-1" };
    throw new Error(`Unexpected route ${path}`);
  });
  return { api: { get, post, token: () => "token" } as unknown as Api, get, post };
}

function queries(post: ReturnType<typeof client>["post"]) {
  return post.mock.calls.filter(([path]) => path === "/query").map(([, body]) => (body as { cypher: string }).cypher);
}

describe("laptop sidebar", () => {
  it("lists the family from the graph, marks the viewer and the current page", async () => {
    const { api } = client();
    render(<Sidebar active="Explore" client={api} />);
    const people = await screen.findByRole("list", { name: "People" });
    expect(within(people).getByText("Priya")).toBeTruthy();
    expect(within(people).getByText("Parent, you")).toBeTruthy();
    expect(within(people).getByText("Rohan")).toBeTruthy();
    expect(within(people).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByRole("link", { name: "Explore" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Who covered" }).getAttribute("aria-current")).toBeNull();
    expect(screen.getByRole("link", { name: "Who covered" }).getAttribute("href")).toBe("/app/covered");
    expect(screen.getByRole("link", { name: /^Family\s*Admin$/ }).getAttribute("href")).toBe("/app/family");
    for (const name of SEED) expect(screen.queryByText(name)).toBeNull();
  });

  it("hides the admin Family row from members", async () => {
    const { api } = client({ admin: false });
    render(<Sidebar active="Explore" client={api} />);
    await screen.findByText("Nikhil");
    expect(screen.queryByRole("link", { name: /^Family\s*Admin$/ })).toBeNull();
  });

  it("moves inside the app on a plain click", async () => {
    const { api } = client();
    render(<Sidebar active="Explore" client={api} />);
    fireEvent.click(screen.getByRole("link", { name: "Who covered" }));
    expect(window.location.pathname).toBe("/app/covered");
  });

  it("shows For you right after Family thread only when the thread passes it, and the button opens the panel", async () => {
    const { api } = client();
    const onOpen = vi.fn();
    render(<Sidebar active="Family thread" client={api} forYou={{ count: 2, open: false, onOpen }} />);
    const nav = screen.getByRole("navigation", { name: "Main" });
    const entries = Array.from(nav.children).map((element) => element.getAttribute("aria-label") ?? element.textContent);
    expect(entries.slice(0, 2)).toEqual(["Family thread", "For you, 2 need you"]);
    const button = within(nav).getByRole("button", { name: "For you, 2 need you" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(button.textContent).toContain("2");
    fireEvent.click(button);
    expect(onOpen).toHaveBeenCalledTimes(1);
    cleanup();
    render(<Sidebar active="Fixes" client={api} />);
    expect(screen.queryByRole("button", { name: /For you/ })).toBeNull();
  });
});

describe("explore", () => {
  it("loads presets from the server and runs the first one once", async () => {
    const { api, post } = client();
    render(<Explore client={api} />);
    expect(await screen.findByRole("button", { name: "Every place" })).toBeTruthy();
    await screen.findByText("1 row, 3 ms");
    expect(queries(post)).toEqual([presets[0].cypher]);
    expect((screen.getByLabelText("Cypher query") as HTMLTextAreaElement).value).toBe(presets[0].cypher);
    for (const name of SEED) expect(screen.queryByText(new RegExp(name))).toBeNull();
  });

  it("swaps the text and fires one request when a preset is chosen", async () => {
    const { api, post } = client();
    render(<Explore client={api} />);
    await screen.findByText("1 row, 3 ms");
    fireEvent.click(screen.getByRole("button", { name: "Every place" }));
    expect((screen.getByLabelText("Cypher query") as HTMLTextAreaElement).value).toBe(presets[1].cypher);
    await waitFor(() => expect(queries(post)).toEqual([presets[0].cypher, presets[1].cypher]));
  });

  it("never lets a slow earlier answer replace a newer one", async () => {
    let releaseFirst: (value: unknown) => void = () => undefined;
    const first = new Promise((resolve) => { releaseFirst = resolve; });
    const query = vi.fn(async (cypher: string) => cypher === presets[0].cypher ? first : answer([{ place: "Library" }]));
    const { api } = client({ query });
    render(<Explore client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Every place" }));
    expect(await screen.findByText("Library")).toBeTruthy();
    releaseFirst(answer([{ name: "Stale row" }]));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText("Stale row")).toBeNull();
    expect(screen.getByText("Library")).toBeTruthy();
  });

  it("shows the backend's refusal for a write query", async () => {
    const query = vi.fn(async (cypher: string) => {
      if (cypher.startsWith("CREATE")) throw new ApiError(400, "only read-only queries are allowed");
      return answer([{ name: "Priya" }]);
    });
    const { api } = client({ query });
    render(<Explore client={api} />);
    await screen.findByText("1 row, 3 ms");
    fireEvent.change(screen.getByLabelText("Cypher query"), { target: { value: "CREATE (n:Person) RETURN n LIMIT 1" } });
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    expect((await screen.findByRole("alert")).textContent).toBe("only read-only queries are allowed");
  });

  it("disables Graph for an edited query whose answer is values only", async () => {
    const { api } = client();
    render(<Explore client={api} />);
    await screen.findByText("1 row, 3 ms");
    fireEvent.change(screen.getByLabelText("Cypher query"), { target: { value: "MATCH (p:Person) RETURN p.role AS role LIMIT 5" } });
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Graph" }).hasAttribute("disabled")).toBe(true));
  });

  it("draws an untouched preset's companion through a one-use ticket", async () => {
    const { api, post } = client();
    render(<Explore client={api} />);
    await screen.findByText("1 row, 3 ms");
    fireEvent.click(screen.getByRole("tab", { name: "Graph" }));
    const frame = await screen.findByTitle("Query result drawn by Relate");
    await waitFor(() => expect(frame.getAttribute("src")).toBe("http://api.test/query/viz/ticket-1"));
    const ticket = post.mock.calls.find(([path]) => path === "/query/viz-ticket");
    expect(ticket?.[1]).toEqual({ cypher: presets[0].graph });
  });
});

describe("who covered", () => {
  it("renders the server ledger with no seed names", async () => {
    const { api } = client();
    render(<WhoCovered client={api} />);
    expect(await screen.findByText("3 of 4")).toBeTruthy();
    expect(screen.getByText("1 of 4")).toBeTruthy();
    expect(screen.getAllByText("Gets a break")).toHaveLength(1);
    expect(screen.getByText(/Nikhil isn’t asked first/)).toBeTruthy();
    expect(screen.getByText("Nikhil covered for Priya")).toBeTruthy();
    expect(screen.getByText(/The last 28 days/)).toBeTruthy();
    const main = screen.getByRole("main");
    for (const name of SEED) expect(within(main).queryByText(new RegExp(name))).toBeNull();
  });

  it("says when the ledger can't load", async () => {
    const { api, get } = client();
    get.mockImplementation(async (path: string) => {
      if (path === "/ledger") throw new ApiError(500, "ledger failed");
      if (path === "/me") return { person_id: "priya", name: "Priya", admin: true, household_name: "The Patels" };
      return structuredClone(graph);
    });
    render(<WhoCovered client={api} />);
    expect((await screen.findByRole("alert")).textContent).toBe("ledger failed");
  });
});
