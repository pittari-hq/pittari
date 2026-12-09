import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { LogOut, ShieldCheck, Terminal } from "lucide-react";
import { IS_MOCK_MODE } from "../api";
import { useAuth } from "../context/AuthContext";

interface LayoutProps {
  children: React.ReactNode;
  buyerMode?: boolean;
}

export function Layout({ children, buyerMode = false }: LayoutProps) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate("/");
  };

  return (
    <div className="min-h-screen flex flex-col bg-[#FAF9F6] text-[#111318]">
      <header className="sticky top-0 z-40 border-b border-stone-200/90 bg-[#FAF9F6]/90 backdrop-blur-md">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2.5 group">
            <div className="w-8 h-8 rounded-lg bg-[#111318] text-[#FAF9F6] flex items-center justify-center font-mono text-sm font-semibold tracking-tight group-hover:bg-emerald-700 transition-colors">
              P.
            </div>
            <div className="flex items-baseline gap-2">
              <span className="font-semibold tracking-tight text-lg">Pittari</span>
              <span className="hidden sm:inline text-xs font-mono text-stone-500">
                {buyerMode ? "buyer preview" : "open-source"}
              </span>
            </div>
          </Link>

          <div className="flex items-center gap-3">
            {IS_MOCK_MODE && (
              <span
                className="hidden md:inline-flex items-center gap-1.5 text-xs font-mono px-2.5 py-1 rounded-full bg-amber-50 text-amber-800 border border-amber-200"
                title="Running against local stateful mock backend (ready for AWS API Gateway + S3 + Cognito)"
              >
                <span className="w-1.5 h-1.5 rounded-full bg-amber-500" />
                Local Preview Mode
              </span>
            )}

            {!buyerMode && (
              <>
                <Link
                  to="/claim/demo"
                  className="text-sm text-stone-600 hover:text-[#111318] transition-colors hidden sm:inline"
                >
                  Interactive Demo
                </Link>
                {user ? (
                  <div className="flex items-center gap-2.5 pl-2 border-l border-stone-200">
                    <div className="text-right hidden sm:block">
                      <div className="text-xs font-medium leading-tight">{user.name}</div>
                      <div className="text-[11px] text-stone-500 leading-tight">{user.email}</div>
                    </div>
                    <button
                      onClick={handleLogout}
                      className="inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1.5 rounded-md border border-stone-200 hover:bg-stone-100 transition-colors cursor-pointer"
                      title="Sign out"
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      <span>Sign out</span>
                    </button>
                  </div>
                ) : (
                  <Link
                    to="/claim/demo"
                    className="inline-flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded-md bg-[#111318] text-white hover:bg-stone-800 transition-colors"
                  >
                    <Terminal className="w-3.5 h-3.5" />
                    <span>Claim Listing</span>
                  </Link>
                )}
              </>
            )}

            {buyerMode && (
              <span className="inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-800 border border-emerald-200">
                <ShieldCheck className="w-3.5 h-3.5" />
                Blinded & Anonymized Sample
              </span>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1">{children}</main>

      <footer className="border-t border-stone-200 bg-white/60 mt-16">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-8 flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-stone-500">
          <div className="flex items-center gap-3">
            <span className="font-mono font-medium text-stone-700">pittari v0.1.0</span>
            <span>•</span>
            <span>MIT Open Source CLI</span>
            <span>•</span>
            <span>80% seller payout within 7 days</span>
          </div>
          <div className="flex items-center gap-4">
            <span>Zero unauthorized third-party sharing</span>
            <span>•</span>
            <span>Delete your data anytime</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
