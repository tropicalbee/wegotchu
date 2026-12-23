import { useState } from "react";
import type { Api } from "./api";
import { turnOnAlerts } from "./push";
import { message } from "./useOnboarding";

/** The quiet lines under a plan card: what happened to your reason, and one offer of alerts. */
export function PlanNotes({ client, leftOut, nudge }: { client: Api; leftOut?: boolean; nudge?: boolean }) {
  const [result, setResult] = useState("");
  const turnOn = () => turnOnAlerts(client).then(
    (state) => setResult(state === "on" ? "On for this device." : state === "blocked" ? "Your browser blocks alerts for this page. Allow them in its settings." : ""),
    (reason) => setResult(message(reason)),
  );
  return <>
    {leftOut && <p role="status" className="mt-2 px-1 text-caption text-ink-3">Your reason repeats a private note, so we left it out.</p>}
    {nudge && <p className="mt-2 px-1 text-caption text-ink-3">
      {result ? <span role="status">{result}</span> : <>Want a nudge next time? <button type="button" onClick={() => void turnOn()} className="text-ink underline">Turn on alerts</button></>}
    </p>}
  </>;
}
