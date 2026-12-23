export type MessageItem = {
  kind: "message"; id: string; person_id: string; name: string; text: string; ts: string;
};
export type RunItem = {
  kind: "run"; run_id: string; reporter_id: string | null; reporter_name: string | null;
  text: string; ts: string; status: "running" | "done" | "error";
  summary: string | null; plan_ids: string[]; retry?: boolean; practice?: boolean; clear?: boolean;
};
/** Runs with no plan where there is nothing to ask anyone: the summary already says why. */
export const nothingToAsk = (run: RunItem) => Boolean(run.practice || run.clear);
export type ThreadItem = MessageItem | RunItem;
export type Approval = {
  person_id: string; name: string; decision: "approve" | "decline" | null;
  decided_by: string | null; decided_by_name: string | null; note: string | null; reason: string | null;
};
export type Card = {
  plan_id: string; run_id: string; title: string; summary: string;
  mine: string | null; others: string[];
  steps: { time: string; text: string }[]; checked: boolean;
  fairness: { covered: number; of: number } | null;
  approvals: Approval[];
  my_decision: "approve" | "decline" | null; can_approve: boolean;
  decide_for: { person_id: string; name: string }[];
  ready_to_apply: boolean; applied: boolean; state: string;
  superseded: boolean; superseded_by: string | null;
  outdated?: boolean;
  cancelled: boolean; cancelled_by_name: string | null; can_cancel: boolean;
  closed: boolean; expired: boolean; closes_at: string | null; closes_text: string | null; status_text: string | null;
  next_plan_id: string | null; retrying: boolean; gave_up: boolean;
  /** Offered although it leans on someone again, because nobody else can. */
  last_resort?: boolean;
  last_resort_person?: { person_id: string; name: string } | null;
};
export type StepLine = {
  id: string; kind: "own" | "other" | "fairness" | "counter";
  text: string; name?: string; person_id?: string; message_id?: string;
  decision?: "accept" | "counter" | "reject";
};
export type Choice = { id: string; title: string; when?: string | null; change?: "cancel" | "cover" };
export type LocalItem = {
  id: string; kind: "question" | "answer" | "other"; text: string; ts: string;
  cypher?: string; replyTo?: string;
  /** Plans to pick from, and the words to send again with the pick. */
  choices?: Choice[]; ask?: string;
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
  | { type: "decided"; planId: string; decision: "approve" | "decline"; personId?: string; own: boolean }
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
      const approvals = card.approvals.map((approval) => approval.person_id === action.personId ? { ...approval, decision: action.decision } : approval);
      // An answer for someone else leaves the viewer's own decision, rights and readiness to the refresh.
      const next = action.own
        ? { ...card, my_decision: action.decision, can_approve: false, ready_to_apply: action.decision === "decline" ? false : card.ready_to_apply, approvals }
        : { ...card, approvals, decide_for: card.decide_for.filter((person) => person.person_id !== action.personId) };
      return { ...state, cards: { ...state.cards, [action.planId]: next } };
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
