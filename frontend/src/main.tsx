import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App";
import { setUnauthorizedHandler } from "./app/api";
import { navigate } from "./app/navigation";

// Scripted reveals hide their start state only when this runs (see .js rules in index.css).
document.documentElement.classList.add("js");
setUnauthorizedHandler(() => navigate("/app/join"));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
