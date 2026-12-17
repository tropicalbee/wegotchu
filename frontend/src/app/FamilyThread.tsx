import { useEffect } from "react";
import api from "./api";
import { Desktop } from "./Desktop";
import { useLayout } from "./layout";
import { prefetch } from "./screenCache";
import { Thread } from "./Thread.tsx";

/** One family thread: the phone column under 768px, the laptop window from there up. */
export function FamilyThread() {
  // Once the thread is on screen, warm the screens a person is most likely to open next.
  useEffect(() => { prefetch(api, ["settings", "fixes", "covered", "family", "notes"]); }, []);
  return useLayout() === "phone" ? <Thread /> : <Desktop />;
}
