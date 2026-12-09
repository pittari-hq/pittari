import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AuthProvider } from "./context/AuthContext";
import { HomePage } from "./pages/HomePage";
import { ClaimPage } from "./pages/ClaimPage";
import { PoliciesPage } from "./pages/PoliciesPage";
import { TutorialPage } from "./pages/TutorialPage";
import { RepoAccessPage } from "./pages/RepoAccessPage";
import { ProcessingPage } from "./pages/ProcessingPage";
import { DashboardPage } from "./pages/DashboardPage";
import { BuyerListingPage } from "./pages/BuyerListingPage";

function ScrollToTop() {
  const { pathname } = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);
  return null;
}

export function AppRoutes() {
  return (
    <AuthProvider>
      <ScrollToTop />
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/claim/:token" element={<ClaimPage />} />
        <Route path="/onboarding/:id/policies" element={<PoliciesPage />} />
        <Route path="/onboarding/:id/tutorial" element={<TutorialPage />} />
        <Route path="/onboarding/:id/repos" element={<RepoAccessPage />} />
        <Route path="/listings/:id/processing" element={<ProcessingPage />} />
        <Route path="/listings/:id" element={<DashboardPage />} />
        <Route path="/l/:slug" element={<BuyerListingPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AuthProvider>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
