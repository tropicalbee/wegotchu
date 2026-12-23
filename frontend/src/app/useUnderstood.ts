import { useCallback, useState } from "react";
import api, { type Api } from "./api";
import { navigate, returnTo } from "./navigation";
import { seen, type Me } from "./onboarding";
import { type OwnCommitment } from "./useCalendar";
import { useOnboarding } from "./useOnboarding";

export type Flexibility = "fixed" | "movable" | "droppable";
export type Proposal = { id: string; kind: string; from_id: string; to_id?: string; reason: string; props: { flexibility?: Flexibility } };
export function useUnderstood(client: Api = api) {
  const [answers, setAnswers] = useState<Record<string, "yes" | "no">>({});
  const [flexibility, setFlexibility] = useState<Record<string, Flexibility>>({});
  const load = useCallback(async () => {
    const me = await client.get<Me>("/me");
    await client.post(`/builder/propose/${encodeURIComponent(me.person_id)}`, {});
    const [pending, commitments] = await Promise.all([client.get<Record<string, Proposal[]>>("/builder/pending"), client.get<{ commitments: OwnCommitment[] }>("/me/commitments")]);
    return { me, proposals: pending[me.person_id] ?? [], commitments: commitments.commitments };
  }, [client]);
  const state = useOnboarding(load);
  const confirm = () => state.action("confirm", async () => {
    const ids = (state.data?.proposals ?? []).filter((proposal) => proposal.kind !== "flexibility" && answers[proposal.id] === "yes").map((proposal) => proposal.id);
    if (ids.length || Object.keys(flexibility).length) await client.post("/builder/confirm", { person_id: state.data!.me.person_id, proposal_ids: ids, flexibility });
    seen("understood_seen", true);
    navigate(returnTo() ?? "/app/notes"); return true;
  });
  return { ...state, answers, flexibility, answer: (id: string, value: "yes" | "no") => setAnswers((old) => ({ ...old, [id]: value })), chooseFlexibility: (id: string, value: Flexibility) => setFlexibility((old) => ({ ...old, [id]: value })), confirm };
}
