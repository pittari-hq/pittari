import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArrowRight, ChevronDown, ChevronUp, FileCheck2, ShieldAlert } from "lucide-react";
import { api, type Listing } from "../api";
import { POLICY_DOCUMENTS, POLICY_VERSIONS } from "../legal/policies";
import { Layout } from "../components/Layout";
import { OnboardingStepper } from "../components/OnboardingStepper";

export function PoliciesPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();

  const [listing, setListing] = useState<Listing | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ seller: true });
  const [accepted, setAccepted] = useState({
    usage: false,
    privacy: false,
    seller: false,
    ownership: false,
  });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    void api
      .getListing(id)
      .then(setListing)
      .catch(() => navigate("/claim/demo"));
  }, [id, navigate]);

  const allChecked =
    accepted.usage && accepted.privacy && accepted.seller && accepted.ownership;

  const handleContinue = async () => {
    if (!allChecked) return;
    setError(null);
    setSubmitting(true);
    try {
      await api.acceptPolicies(id, {
        usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
        privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
        sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
        ownershipAttestation: true,
      });
      navigate(`/onboarding/${id}/tutorial`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not record policy acceptance.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Layout>
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-10">
        <OnboardingStepper currentStep={2} />

        <div className="mb-8 space-y-2">
          <div className="inline-flex items-center gap-2 text-xs font-mono text-emerald-800 bg-emerald-50 border border-emerald-200 px-3 py-1 rounded-full">
            <FileCheck2 className="w-3.5 h-3.5" />
            <span>Step 2 of 5 • Agreements &amp; Privacy Guarantees</span>
          </div>
          <h1 className="font-editorial text-3xl sm:text-4xl text-[#111318]">
            Review &amp; accept Pittari&apos;s agreements.
          </h1>
          <p className="text-sm text-stone-600 max-w-2xl">
            Plain-English summaries first, full policy text right below. Nothing leaves your
            private vault or is shown to buyers without your explicit approval.
          </p>
        </div>

        <div className="space-y-4">
          {POLICY_DOCUMENTS.map((doc) => {
            const isOpen = Boolean(expanded[doc.id]);
            const isChecked = accepted[doc.id];
            return (
              <div
                key={doc.id}
                className={`rounded-xl bg-white border transition-colors ${
                  isChecked ? "border-emerald-300 shadow-2xs" : "border-stone-200"
                }`}
              >
                <div className="p-5">
                  <div className="flex items-start justify-between gap-4">
                    <div className="space-y-1.5">
                      <div className="flex items-center gap-2">
                        <h2 className="font-semibold text-base text-[#111318]">{doc.title}</h2>
                        <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-stone-100 text-stone-600">
                          v{doc.version}
                        </span>
                      </div>
                      <p className="text-xs text-stone-600 leading-relaxed">{doc.summary}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setExpanded((prev) => ({ ...prev, [doc.id]: !prev[doc.id] }))}
                      className="inline-flex items-center gap-1 text-xs font-medium text-stone-600 hover:text-[#111318] shrink-0 cursor-pointer"
                    >
                      <span>{isOpen ? "Hide full text" : "Read full text"}</span>
                      {isOpen ? (
                        <ChevronUp className="w-4 h-4" />
                      ) : (
                        <ChevronDown className="w-4 h-4" />
                      )}
                    </button>
                  </div>

                  <ul className="mt-3.5 space-y-1.5 text-xs text-stone-700">
                    {doc.bullets.map((b) => (
                      <li key={b} className="flex items-start gap-2">
                        <span className="text-emerald-600 font-bold mt-0.5">•</span>
                        <span>{b}</span>
                      </li>
                    ))}
                  </ul>

                  {isOpen && (
                    <div className="mt-4 pt-4 border-t border-stone-100 space-y-2.5 text-xs text-stone-600 bg-stone-50/70 rounded-lg p-4 leading-relaxed">
                      {doc.fullText.map((para) => (
                        <p key={para}>{para}</p>
                      ))}
                    </div>
                  )}

                  <label className="mt-4 pt-3 border-t border-stone-100 flex items-center gap-2.5 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={isChecked}
                      onChange={(e) =>
                        setAccepted((prev) => ({ ...prev, [doc.id]: e.target.checked }))
                      }
                      className="w-4 h-4 rounded border-stone-300 accent-emerald-700 cursor-pointer"
                    />
                    <span className="text-xs font-medium text-[#111318]">
                      I have read and accept the {doc.title} (v{doc.version})
                    </span>
                  </label>
                </div>
              </div>
            );
          })}

          {/* Ownership attestation */}
          <div className="rounded-xl bg-amber-50/70 border border-amber-200 p-5">
            <label className="flex items-start gap-3 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={accepted.ownership}
                onChange={(e) =>
                  setAccepted((prev) => ({ ...prev, ownership: e.target.checked }))
                }
                className="w-4 h-4 mt-0.5 rounded border-amber-400 accent-emerald-700 cursor-pointer"
              />
              <div className="space-y-1">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-950">
                  <ShieldAlert className="w-4 h-4 text-amber-700" />
                  <span>Repository Ownership &amp; Authority Attestation</span>
                </div>
                <p className="text-xs text-amber-900/90 leading-relaxed">
                  I confirm that I will only approve repositories I own or have legal authority to
                  license (and I will exclude employer or client-owned repositories on the Repo
                  Access screen).
                </p>
              </div>
            </label>
          </div>
        </div>

        {error && (
          <div className="mt-4 text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-3">
            {error}
          </div>
        )}

        <div className="mt-8 flex flex-col sm:flex-row items-center justify-between gap-4">
          <button
            type="button"
            onClick={() =>
              setAccepted({ usage: true, privacy: true, seller: true, ownership: true })
            }
            className="text-xs font-medium text-stone-600 hover:text-[#111318] underline cursor-pointer"
          >
            Check all agreements above
          </button>

          <button
            type="button"
            disabled={!allChecked || submitting || !listing}
            onClick={handleContinue}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-6 py-3 rounded-lg bg-[#111318] text-white text-sm font-medium hover:bg-stone-800 disabled:opacity-40 transition-colors cursor-pointer"
          >
            <span>Accept &amp; See How Pittari Works</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </div>
      </div>
    </Layout>
  );
}
