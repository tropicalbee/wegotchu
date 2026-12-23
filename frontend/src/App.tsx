import { useEffect, useLayoutEffect, useState, type ReactNode } from "react";
import { SignedOut } from "./app/Access";
import { SetupCode } from "./app/SetupCode";
import api, { setUnauthorizedHandler } from "./app/api";
import { navigate } from "./app/navigation";
import { chooseNext } from "./app/onboarding";
import { AddPlans } from "./app/AddPlans";
import { Calendar } from "./app/Calendar";
import { CompareRun } from "./app/CompareRun";
import { Desktop } from "./app/Desktop";
import { Explore } from "./app/Explore";
import { FixDetail, Fixes } from "./app/Fixes";
import { useLayout } from "./app/layout";
import { SettingsDesktop } from "./app/SettingsDesktop";
import { FamilyThread } from "./app/FamilyThread";
import { Household } from "./app/Household";
import { HouseholdDesktop } from "./app/HouseholdDesktop";
import { Invites } from "./app/Invites";
import { Join } from "./app/Join";
import { MyCalendar, MyCalendarDesktop } from "./app/MyCalendar";
import { Notes } from "./app/Notes";
import { Places } from "./app/Places";
import { Profile, ProfileDesktop } from "./app/Profile";
import { Settings } from "./app/Settings";
import { StartFamily } from "./app/StartFamily";
import { Understood } from "./app/Understood";
import { WhoCovered } from "./app/WhoCovered";
import { Landing } from "./landing/Landing";
import { Skeleton } from "./app/ThreadStates";

/** Screens that exist in a phone and a laptop form pick by width, like the family thread does. */
function ByLayout({ phone, laptop }: { phone: ReactNode; laptop: ReactNode }) {
  return <>{useLayout() === "phone" ? phone : laptop}</>;
}

export default function App() {
  const [path, setPath] = useState(window.location.pathname + window.location.hash);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  // A layout effect: a child's own effect may navigate before a passive effect here would be listening.
  useLayoutEffect(() => {
    // An invite link open on screen keeps its code and joins with it.
    setUnauthorizedHandler(() => { if (!window.location.pathname.startsWith("/app/join")) navigate("/app/signed-out"); });
    const changed = () => setPath(window.location.pathname + window.location.hash);
    window.addEventListener("popstate", changed);
    return () => window.removeEventListener("popstate", changed);
  }, []);
  useEffect(() => {
    if (path !== "/app") { setReady(false); return; }
    let active = true;
    void chooseNext(api).then((next) => { if (!active) return; if (next !== "/app") navigate(next); else setReady(true); }).catch(() => { if (active) setError("Can't reach wegotchu. Check your connection."); });
    return () => { active = false; };
  }, [path]);
  if (path.startsWith("/app/start") && new URLSearchParams(window.location.hash.slice(1)).has("setup")) return <SetupCode />;
  if (path.startsWith("/app/setup")) return <SetupCode />;
  if (path.startsWith("/app/start")) return <StartFamily />;
  if (path.startsWith("/app/places")) return <Places />;
  if (path.startsWith("/app/invites")) return <Invites />;
  if (path.startsWith("/app/join")) return <Join />;
  if (path.startsWith("/app/calendar")) return <Calendar />;
  if (path.startsWith("/app/plans")) return <AddPlans />;
  if (path.startsWith("/app/understood")) return <Understood />;
  if (path.startsWith("/app/notes")) return <Notes />;
  if (path.startsWith("/app/compare")) return <CompareRun runId={path.startsWith("/app/compare/") ? decodeURIComponent(path.slice("/app/compare/".length).split("#")[0]) : undefined} />;
  if (path.startsWith("/app/my-calendar")) return <ByLayout phone={<MyCalendar />} laptop={<MyCalendarDesktop />} />;
  if (path.startsWith("/app/settings")) return <ByLayout phone={<Settings />} laptop={<SettingsDesktop />} />;
  if (path.startsWith("/app/profile")) return <ByLayout phone={<Profile />} laptop={<ProfileDesktop />} />;
  if (path.startsWith("/app/family")) return <ByLayout phone={<Household />} laptop={<HouseholdDesktop />} />;
  if (path.startsWith("/app/desktop")) return <Desktop />;
  if (path.startsWith("/app/explore")) return <Explore />;
  if (path.startsWith("/app/covered")) return <WhoCovered />;
  if (path.startsWith("/app/fixes/")) return <FixDetail runId={decodeURIComponent(path.slice("/app/fixes/".length).split("#")[0])} />;
  if (path.startsWith("/app/fixes")) return <Fixes />;
  if (path.startsWith("/app/signed-out")) return <SignedOut />;
  if (path === "/app" && !ready && !error) return <ul role="status" aria-busy="true" aria-label="Loading your family" className="mx-auto max-w-[30rem] px-5 py-7"><Skeleton /></ul>;
  if (path === "/app" && !ready) return <div role="alert" className="mx-auto max-w-[30rem] px-5 py-7 text-ink-2">{error}{error && <button type="button" className="mt-3 block text-ink" onClick={() => { setError(""); void chooseNext(api).then((next) => next === "/app" ? setReady(true) : navigate(next)).catch(() => setError("Can't reach wegotchu. Check your connection.")); }}>Retry</button>}</div>;
  return path.startsWith("/app") ? (api.token() ? <FamilyThread /> : <Join />) : <Landing />;
}
