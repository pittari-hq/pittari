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
import { AdminPage } from "./pages/AdminPage";
import { AgreementsPage } from "./pages/AgreementsPage";
import { CardPage } from "./pages/CardPage";
import { ClaimPage } from "./pages/ClaimPage";
import { CliPage } from "./pages/CliPage";
import { ConfirmEmailPage } from "./pages/ConfirmEmailPage";
import { HowItWorksPage } from "./pages/HowItWorksPage";
import { BountyPage } from "./pages/BountyPage";
import { HomePage } from "./pages/HomePage";
import { PrivacyPage } from "./pages/PrivacyPage";
import { FaqPage } from "./pages/FaqPage";
import { ProfilePage } from "./pages/ProfilePage";
import { QuotePage } from "./pages/QuotePage";
import { RequestPage } from "./pages/RequestPage";
import { DeletedPage, SettingsPage } from "./pages/SettingsPage";
import { UsernamePage } from "./pages/UsernamePage";
import { GoogleCallbackPage, StartPage } from "./pages/StartPage";
import {
  ADMIN_PATH,
  AGREEMENTS_PATH,
  cardPath,
  cliPath,
  confirmEmailPath,
  FAQ_PATH,
  HOW_IT_WORKS_PATH,
  PRIVACY_PATH,
  profilePath,
  QUOTE_PATH,
  requestPath,
  START_PATH,
  USERNAME_PATH,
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
          <Route path="/" element={<HomePage tab="cards" />} />
          <Route path="/bounties" element={<HomePage tab="bounties" />} />
          <Route path="/bounties/:id" element={<BountyPage />} />
          <Route path={START_PATH} element={<StartPage />} />
          <Route
            path="/auth/google/callback"
            element={<GoogleCallbackPage />}
          />
          <Route path="/claim/:token" element={<ClaimPage />} />
          <Route path={cliPath(":code")} element={<CliPage />} />
          <Route path={cardPath(":id")} element={<CardPage />} />
          <Route path={requestPath(":token")} element={<RequestPage />} />
          <Route
            path={confirmEmailPath(":token")}
            element={<ConfirmEmailPage />}
          />
          <Route path={ADMIN_PATH} element={<AdminPage />} />
          <Route path={profilePath(":profileId")} element={<ProfilePage />} />
          <Route path={USERNAME_PATH} element={<UsernamePage />} />
          <Route path={HOW_IT_WORKS_PATH} element={<HowItWorksPage />} />
          <Route path={QUOTE_PATH} element={<QuotePage />} />
          <Route path={AGREEMENTS_PATH} element={<AgreementsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path={PRIVACY_PATH} element={<PrivacyPage />} />
          <Route path={FAQ_PATH} element={<FaqPage />} />
          <Route path="/deleted" element={<DeletedPage />} />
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
