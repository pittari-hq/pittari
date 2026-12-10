import { useEffect } from "react";
import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import { MotionConfig } from "framer-motion";
import { AuthProvider } from "./context/AuthContext";
import { AgreementsPage } from "./pages/AgreementsPage";
import { ClaimPage } from "./pages/ClaimPage";
import {
  GitHubCallbackPage,
  GitHubDemoPage,
  GitHubStartPage,
} from "./pages/GitHubPages";
import { HowItWorksPage } from "./pages/HowItWorksPage";
import { BountyPage } from "./pages/BountyPage";
import { HomePage } from "./pages/HomePage";
import { PrivacyPage } from "./pages/PrivacyPage";
import { QuotePage } from "./pages/QuotePage";
import { ProcessingPage } from "./pages/ProcessingPage";
import { ReposPage } from "./pages/ReposPage";
import { DeletedPage, SettingsPage } from "./pages/SettingsPage";
import { GoogleCallbackPage, StartPage, UploadPage } from "./pages/StartPage";
import {
  AGREEMENTS_PATH,
  HOW_IT_WORKS_PATH,
  UPLOAD_PATH,
  PRIVACY_PATH,
  QUOTE_PATH,
  START_PATH,
} from "./lib/routes";

function ScrollToTop() {
  const { pathname } = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);
  return null;
}

export function AppRoutes() {
  return (
    <MotionConfig reducedMotion="user">
      <AuthProvider>
        <ScrollToTop />
        <Routes>
          <Route path="/" element={<HomePage tab="tasks" />} />
          <Route path="/projects" element={<HomePage tab="projects" />} />
          <Route path="/bounties" element={<HomePage tab="bounties" />} />
          <Route path="/bounties/:id" element={<BountyPage />} />
          <Route path={START_PATH} element={<StartPage />} />
          <Route
            path="/auth/google/callback"
            element={<GoogleCallbackPage />}
          />
          <Route path="/claim/:token" element={<ClaimPage />} />
          <Route path={HOW_IT_WORKS_PATH} element={<HowItWorksPage />} />
          <Route path={QUOTE_PATH} element={<QuotePage />} />
          <Route path={AGREEMENTS_PATH} element={<AgreementsPage />} />
          <Route path={UPLOAD_PATH} element={<UploadPage />} />
          <Route path="/onboarding/:id/repos" element={<ReposPage />} />
          <Route path="/listings/:id/processing" element={<ProcessingPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path={PRIVACY_PATH} element={<PrivacyPage />} />
          <Route path="/deleted" element={<DeletedPage />} />
          <Route path="/github/start/:id" element={<GitHubStartPage />} />
          <Route path="/github/callback" element={<GitHubCallbackPage />} />
          <Route path="/github/demo/:id" element={<GitHubDemoPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </MotionConfig>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
