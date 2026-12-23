import type { Api } from "./api";
import { FieldError } from "./OnboardingState";
import { ALERT_LINES, useAlerts } from "./push";
import { SwitchRow } from "./Switch";

/** Settings: a nudge on this device when someone needs your answer. */
export function AlertsRow({ client }: { client: Api }) {
  const alerts = useAlerts(client);
  return (
    <div className="rounded-2xl border border-line bg-pane px-4">
      <SwitchRow label="Alerts when wegotchu is closed" hint={ALERT_LINES[alerts.state]} on={alerts.state === "on"} disabled={alerts.pending || !["on", "off"].includes(alerts.state)} onChange={() => void alerts.toggle()} />
      <FieldError message={alerts.error} />
    </div>
  );
}
