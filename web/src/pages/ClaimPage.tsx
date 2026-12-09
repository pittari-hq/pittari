import React, { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { motion } from "framer-motion";
import {
  ArrowRight,
  CheckCircle2,
  GitBranch,
  Lock,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { api, type Listing } from "../api";
import { useAuth } from "../context/AuthContext";
import { Layout } from "../components/Layout";
import { OnboardingStepper } from "../components/OnboardingStepper";

function extractHashBundle(hash: string): string | null {
  const m = hash.match(/bundle=([A-Za-z0-9\-_]+)/);
  return m ? m[1] : null;
}

export function ClaimPage() {
  const { token = "demo" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { user, register, login } = useAuth();

  const [listing, setListing] = useState<Listing | null>(null);
  const [mode, setMode] = useState<"register" | "login">("register");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    const bundlePayload = extractHashBundle(location.hash);
    void api.getClaimListing(token, bundlePayload).then((l) => {
      if (active) setListing(l);
    });
    return () => {
      active = false;
    };
  }, [token, location.hash]);

  const routeNext = (attached: Listing) => {
    if (attached.status === "ready") {
      navigate(`/listings/${attached.id}`);
    } else if (attached.status === "processing") {
      navigate(`/listings/${attached.id}/processing`);
    } else if (!attached.policiesAccepted) {
      navigate(`/onboarding/${attached.id}/policies`);
    } else if (!attached.tutorialCompletedAt) {
      navigate(`/onboarding/${attached.id}/tutorial`);
    } else {
      navigate(`/onboarding/${attached.id}/repos`);
    }
  };

  const handleAttachExistingUser = async () => {
    setError(null);
    setSubmitting(true);
    try {
      const attached = await api.attachClaimToCurrentUser(token);
      routeNext(attached);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not claim listing.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (mode === "register") {
        if (!email.includes("@")) throw new Error("Please enter a valid email address.");
        if (password.length < 6) throw new Error("Password must be at least 6 characters.");
        await register({ name: name || email.split("@")[0], email, password });
      } else {
        await login({ email, password });
      }
      const attached = await api.attachClaimToCurrentUser(token);
      routeNext(attached);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Layout>
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-10">
        <OnboardingStepper currentStep={1} />

        <div className="grid lg:grid-cols-12 gap-8 items-start">
          {/* Left: Uploaded Trace Bundle Summary */}
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className="lg:col-span-6 space-y-5"
          >
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-xs font-mono text-emerald-800">
              <CheckCircle2 className="w-3.5 h-3.5" />
              <span>Phase-1 Trace Bundle Received • Claim #{token.slice(0, 12)}</span>
            </div>

            <h1 className="font-editorial text-3xl sm:text-4xl tracking-tight text-[#111318]">
              Claim your uploaded coding traces.
            </h1>
            <p className="text-sm text-stone-600 leading-relaxed">
              Your CLI uploaded client-redacted traces and lightweight git metadata only—no
              repository source code has been shared yet. Create an account or log in to review
              agreements, approve repos, and view your earnings estimate.
            </p>

            {listing && (
              <div className="rounded-xl bg-white border border-stone-200 p-5 space-y-4 shadow-2xs">
                <div className="grid grid-cols-3 gap-3">
                  <div className="rounded-lg bg-stone-50 p-3 border border-stone-100">
                    <div className="text-xs text-stone-500">Sessions</div>
                    <div className="text-2xl font-mono font-semibold text-[#111318]">
                      {listing.sessionCount}
                    </div>
                  </div>
                  <div className="rounded-lg bg-stone-50 p-3 border border-stone-100">
                    <div className="text-xs text-stone-500">Turns</div>
                    <div className="text-2xl font-mono font-semibold text-[#111318]">
                      {listing.turnCount}
                    </div>
                  </div>
                  <div className="rounded-lg bg-stone-50 p-3 border border-stone-100">
                    <div className="text-xs text-stone-500">Repos Linked</div>
                    <div className="text-2xl font-mono font-semibold text-[#111318]">
                      {listing.repos.length}
                    </div>
                  </div>
                </div>

                <div>
                  <div className="text-xs font-medium text-stone-500 mb-2 flex items-center gap-1.5">
                    <Terminal className="w-3.5 h-3.5" />
                    <span>Detected AI Tools</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {listing.agents.map((a) => (
                      <span
                        key={a}
                        className="px-2.5 py-1 rounded-md bg-stone-100 text-stone-800 text-xs font-mono"
                      >
                        {a} ({listing.agentCounts[a] ?? 0})
                      </span>
                    ))}
                  </div>
                </div>

                <div className="pt-3 border-t border-stone-100 flex flex-col gap-2 text-xs text-stone-600">
                  <div className="flex items-center gap-2 text-emerald-800">
                    <ShieldCheck className="w-4 h-4 shrink-0" />
                    <span>
                      Scrubbed locally: <strong>{listing.redaction.secretsRedacted}</strong>{" "}
                      secrets, <strong>{listing.redaction.emailsRedacted}</strong> emails, and{" "}
                      <strong>{listing.redaction.pathsScrubbed}</strong> local paths redacted.
                    </span>
                  </div>
                  <div className="flex items-center gap-2 text-stone-600">
                    <GitBranch className="w-4 h-4 shrink-0" />
                    <span>
                      Codebases remain private until you explicitly approve them in Step 4.
                    </span>
                  </div>
                </div>
              </div>
            )}
          </motion.div>

          {/* Right: Create Account / Log In Card */}
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.08 }}
            className="lg:col-span-6"
          >
            <div className="rounded-2xl bg-white border border-stone-200 p-6 sm:p-7 shadow-sm">
              {user ? (
                <div className="space-y-5">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-full bg-emerald-100 text-emerald-800 flex items-center justify-center font-semibold">
                      {user.name[0]?.toUpperCase() || "D"}
                    </div>
                    <div>
                      <div className="font-semibold text-sm">Signed in as {user.name}</div>
                      <div className="text-xs text-stone-500">{user.email}</div>
                    </div>
                  </div>
                  <p className="text-xs text-stone-600 leading-relaxed">
                    Attach this uploaded trace bundle to your Pittari account to review agreements,
                    select repositories, and view your rough earnings estimate.
                  </p>
                  {error && (
                    <div className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-3">
                      {error}
                    </div>
                  )}
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={handleAttachExistingUser}
                    className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg bg-[#111318] text-white text-sm font-medium hover:bg-stone-800 disabled:opacity-50 transition-colors cursor-pointer"
                  >
                    <span>Claim Listing &amp; Continue</span>
                    <ArrowRight className="w-4 h-4" />
                  </button>
                </div>
              ) : (
                <>
                  <div className="flex rounded-lg bg-stone-100 p-1 mb-6">
                    <button
                      type="button"
                      onClick={() => {
                        setMode("register");
                        setError(null);
                      }}
                      className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                        mode === "register"
                          ? "bg-white text-[#111318] shadow-2xs"
                          : "text-stone-600 hover:text-[#111318]"
                      }`}
                    >
                      Create Account
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setMode("login");
                        setError(null);
                      }}
                      className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                        mode === "login"
                          ? "bg-white text-[#111318] shadow-2xs"
                          : "text-stone-600 hover:text-[#111318]"
                      }`}
                    >
                      Log In
                    </button>
                  </div>

                  <form onSubmit={handleSubmit} className="space-y-4">
                    {mode === "register" && (
                      <div>
                        <label
                          htmlFor="pittari-name"
                          className="block text-xs font-medium text-stone-700 mb-1"
                        >
                          Name (kept strictly private from buyers)
                        </label>
                        <input
                          id="pittari-name"
                          type="text"
                          value={name}
                          onChange={(e) => setName(e.target.value)}
                          placeholder="Alex Rivera"
                          className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600/30 focus:border-emerald-700"
                        />
                      </div>
                    )}

                    <div>
                      <label
                        htmlFor="pittari-email"
                        className="block text-xs font-medium text-stone-700 mb-1"
                      >
                        Email address (for processing &amp; payout notifications)
                      </label>
                      <input
                        id="pittari-email"
                        type="email"
                        required
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="alex@example.com"
                        className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600/30 focus:border-emerald-700"
                      />
                    </div>

                    <div>
                      <label
                        htmlFor="pittari-password"
                        className="block text-xs font-medium text-stone-700 mb-1"
                      >
                        Password
                      </label>
                      <input
                        id="pittari-password"
                        type="password"
                        required
                        minLength={6}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="At least 6 characters"
                        className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600/30 focus:border-emerald-700"
                      />
                    </div>

                    {error && (
                      <div className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-3">
                        {error}
                      </div>
                    )}

                    <button
                      type="submit"
                      disabled={submitting}
                      className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg bg-[#111318] text-white text-sm font-medium hover:bg-stone-800 disabled:opacity-50 transition-colors cursor-pointer"
                    >
                      <span>
                        {mode === "register"
                          ? "Create Account & View Listing"
                          : "Log In & Claim Listing"}
                      </span>
                      <ArrowRight className="w-4 h-4" />
                    </button>
                  </form>

                  <div className="mt-5 pt-4 border-t border-stone-100 flex items-center gap-2 text-[11px] text-stone-500">
                    <Lock className="w-3.5 h-3.5 shrink-0" />
                    <span>
                      Your account details are never shown to buyers. We only email you when your
                      tasks finish processing or when you receive an offer.
                    </span>
                  </div>
                </>
              )}
            </div>
          </motion.div>
        </div>
      </div>
    </Layout>
  );
}
