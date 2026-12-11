import { useCallback } from "react";
import api, { ApiError, type Api, type JoinReply } from "./api";
import { navigate } from "./navigation";
import { setupDraft, type SetupStatus } from "./onboarding";
import { useOnboarding } from "./useOnboarding";

export function useSetup(client: Api = api) {
  const load = useCallback(() => client.get<SetupStatus>("/setup/status"), [client]);
  const state = useOnboarding(load);
  const setup = (household_name: string, name: string, timezone: string) => state.action("name", async () => {
    try {
      const reply = await client.post<JoinReply>("/setup", { setup_code: setupDraft().code, household_name, timezone, you: { name, role: "", can_drive: false } });
      client.acceptSession(reply); setupDraft("", ""); return reply;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) { setupDraft("", error.detail); navigate("/app/setup"); }
      throw error;
    }
  });
  return { ...state, setup };
}
