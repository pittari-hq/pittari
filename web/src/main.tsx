import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { LandingPage } from "./pages/LandingPage";
import { APP_URL } from "./lib/routes";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@fontsource-variable/bricolage-grotesque";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {/* The landing site is this one page; everything else is on the web app's address. */}
    {APP_URL ? (
      <BrowserRouter>
        <LandingPage />
      </BrowserRouter>
    ) : (
      <App />
    )}
  </StrictMode>,
);

// Local development only: a switch on the page for editing its text in place. Never in a build.
if (import.meta.env.DEV)
  void import("./lib/editMode").then((m) => m.startEditMode());
