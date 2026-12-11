export type MessageItem = {
  kind: "message"; id: string; person_id: string; name: string; text: string; ts: string;
};
export type RunItem = {
  kind: "run"; run_id: string; reporter_id: string | null; reporter_name: string | null;
  text: string; ts: string; status: "running" | "done" | "error";
  summary: string | null; plan_ids: string[];
};
export type ThreadItem = MessageItem | RunItem;
export type Card = {
  plan_id: string; run_id: string; title: string; summary: string;
  steps: { time: string; text: string }[]; checked: boolean;
  fairness: { covered: number; of: number } | null;
  approvals: { person_id: string; name: string; decision: string | null }[];
  my_decision: "approve" | "decline" | null; can_approve: boolean;
  ready_to_apply: boolean; applied: boolean;
};
export type StepLine = {
  id: string; kind: "own" | "other" | "fairness" | "counter";
  text: string; name?: string; person_id?: string; message_id?: string;
  decision?: "accept" | "counter" | "reject";
};
export type LocalItem = {
  id: string; kind: "question" | "answer" | "other"; text: string; ts: string;
  cypher?: string; replyTo?: string;
};
export type State = {
  status: "loading" | "ready" | "error"; items: ThreadItem[];
  nextBefore: string | null; cards: Record<string, Card>;
  steps: Record<string, StepLine[]>; hidden: Set<string>;
  local: LocalItem[]; offline: boolean;
};
export type ThreadState = State;
export const initialThreadState: State = {
  status: "loading", items: [], nextBefore: null, cards: {}, steps: {},
  hidden: new Set(), local: [], offline: false,
};
export type ThreadAction =
  | { type: "loaded" | "olderLoaded"; items: ThreadItem[]; nextBefore: string | null }
  | { type: "failed"; error?: string }
  | { type: "cardLoaded"; card: Card }
  | { type: "stepsLoaded"; runId: string; steps: StepLine[] }
  | { type: "decided"; planId: string; decision: "approve" | "decline"; personId?: string }
  | { type: "overruled"; runId: string; messageId: string }
  | { type: "thatsRight"; messageId: string }
  | { type: "localAdded"; item: LocalItem }
  | { type: "offline"; offline: boolean };

function merge(items: ThreadItem[], incoming: ThreadItem[]): ThreadItem[] {
  const byId = new Map(items.map((item) => [item.kind === "run" ? `run:${item.run_id}` : `message:${item.id}`, item]));
  for (const item of incoming) byId.set(item.kind === "run" ? `run:${item.run_id}` : `message:${item.id}`, item);
  return [...byId.values()].sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
}

export function threadReducer(state: State, action: ThreadAction): State {
  switch (action.type) {
    case "loaded":
    case "olderLoaded":
      return { ...state, status: "ready", items: merge(state.items, action.items), nextBefore: action.nextBefore };
    case "failed": return { ...state, status: "error" };
    case "cardLoaded": return { ...state, cards: { ...state.cards, [action.card.plan_id]: action.card } };
    case "stepsLoaded": return { ...state, steps: { ...state.steps, [action.runId]: action.steps } };
    case "decided": {
      const card = state.cards[action.planId];
      if (!card) return state;
      return { ...state, cards: { ...state.cards, [action.planId]: {
        ...card, my_decision: action.decision, can_approve: false,
        ready_to_apply: action.decision === "decline" ? false : card.ready_to_apply,
        approvals: card.approvals.map((approval) => approval.person_id === action.personId ? { ...approval, decision: action.decision } : approval),
      } } };
    }
    case "overruled": return {
      ...state, hidden: new Set([...state.hidden, action.messageId]),
      items: state.items.map((item) => item.kind === "run" && item.run_id === action.runId
        ? { ...item, status: "running", summary: null, plan_ids: [] } : item),
    };
    case "thatsRight": return { ...state, hidden: new Set([...state.hidden, action.messageId]) };
    case "localAdded": return { ...state, local: [...state.local.filter((item) => item.id !== action.item.id), action.item].sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts)) };
    case "offline": return { ...state, offline: action.offline };
  }
}
