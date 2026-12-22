import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StartFamily } from "./StartFamily";
import type { Api } from "./api";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function client(status: Record<string, unknown>) {
  return {
    token: () => "", session: () => ({ token: false, person_id: "", admin: false }),
    get: vi.fn(async (path: string) => {
      if (path === "/setup/status") return status;
      throw new Error(`Unexpected route ${path}`);
    }),
    post: vi.fn(async () => ({})),
  } as unknown as Api;
}

describe("provider key notice on the family setup screen", () => {
  it("renders the text the backend sends", async () => {
    render(<StartFamily client={client({ state: "empty", provider_key_notice: "Priya needs a key for Dev's family" })} />);
    expect((await screen.findByRole("note")).textContent).toBe("Priya needs a key for Dev's family");
  });

  it("shows no note when the field is absent", async () => {
    render(<StartFamily client={client({ state: "empty" })} />);
    await screen.findByText("Who’s in your family?");
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("shows no note when the field is null", async () => {
    const api = client({ state: "empty", provider_key_notice: null });
    render(<StartFamily client={api} />);
    await screen.findByText("Who’s in your family?");
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith("/setup/status"));
    expect(screen.queryByRole("note")).toBeNull();
  });
});
