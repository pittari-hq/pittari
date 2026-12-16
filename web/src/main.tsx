import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@fontsource-variable/bricolage-grotesque";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// Local development only: a switch on the page for editing its text in place. Never in a build.
if (import.meta.env.DEV)
  void import("./lib/editMode").then((m) => m.startEditMode());
