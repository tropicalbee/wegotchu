import { AnotherDevice, RecoveryCode, SetupCode, SignedOut } from "./app/Access";
import { AddPlans } from "./app/AddPlans";
import { Calendar } from "./app/Calendar";
import { CompareRun } from "./app/CompareRun";
import { FamilyThread } from "./app/FamilyThread";
import { Household } from "./app/Household";
import { Invites } from "./app/Invites";
import { Join } from "./app/Join";
import { Notes } from "./app/Notes";
import { Places } from "./app/Places";
import { Settings } from "./app/Settings";
import { StartFamily } from "./app/StartFamily";
import { Understood } from "./app/Understood";
import { Landing } from "./landing/Landing";

export default function App() {
  const path = window.location.pathname;
  if (path.startsWith("/app/start")) return <StartFamily />;
  if (path.startsWith("/app/places")) return <Places />;
  if (path.startsWith("/app/invites")) return <Invites />;
  if (path.startsWith("/app/join")) return <Join />;
  if (path.startsWith("/app/calendar")) return <Calendar />;
  if (path.startsWith("/app/plans")) return <AddPlans />;
  if (path.startsWith("/app/understood")) return <Understood />;
  if (path.startsWith("/app/notes")) return <Notes />;
  if (path.startsWith("/app/compare")) return <CompareRun />;
  if (path.startsWith("/app/settings")) return <Settings />;
  if (path.startsWith("/app/family")) return <Household />;
  if (path.startsWith("/app/setup-code")) return <SetupCode />;
  if (path.startsWith("/app/recovery")) return <RecoveryCode />;
  if (path.startsWith("/app/signed-out")) return <SignedOut />;
  if (path.startsWith("/app/devices")) return <AnotherDevice />;
  return path.startsWith("/app") ? <FamilyThread /> : <Landing />;
}
