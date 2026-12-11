import { Desktop } from "./Desktop";
import { useLayout } from "./layout";
import { Thread } from "./Thread.tsx";

/** One family thread: the phone column under 768px, the laptop window from there up. */
export function FamilyThread() {
  return useLayout() === "phone" ? <Thread /> : <Desktop />;
}
