import { useEffect, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { AnimatePresence, motion } from "framer-motion";
import { X } from "lucide-react";
import { api } from "../api";
import {
  POLICY_DOCUMENTS,
  POLICY_VERSIONS,
  type PolicyDocument,
} from "../legal/policies";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import {
  Button,
  Checkbox,
  ErrorText,
  errorMessage,
  Loading,
  TextButton,
  Title,
} from "../components/ui";
import {
  HOW_IT_WORKS_PATH,
  pathAfterAgreements,
  SIGN_IN,
  START_PATH,
} from "../lib/routes";

type Key = PolicyDocument["id"] | "ownership";
const ALL_KEYS: Key[] = [...POLICY_DOCUMENTS.map((d) => d.id), "ownership"];

/** The full text of one agreement, read without leaving the step. */
function DocumentSheet({
  doc,
  onClose,
}: {
  doc: PolicyDocument;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <motion.div
      className="fixed inset-0 z-40 flex justify-end bg-black/60"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      onClick={onClose}
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label={doc.title}
        className="flex h-full w-full max-w-lg flex-col border-l border-line bg-panel"
        initial={{ x: 40 }}
        animate={{ x: 0 }}
        exit={{ x: 40 }}
        transition={{ type: "tween", duration: 0.2 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-line px-6 py-4">
          <div>
            <h2 className="font-display text-lg font-semibold">{doc.title}</h2>
            <p className="font-mono text-xs text-dim">Version {doc.version}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            autoFocus
            className="rounded-md p-1.5 text-mute hover:bg-raise hover:text-paper"
          >
            <X className="size-4" aria-hidden />
          </button>
        </div>
        <div className="space-y-4 overflow-y-auto px-6 py-5 text-sm leading-relaxed text-mute">
          {doc.fullText.map((paragraph) => (
            <p key={paragraph}>{paragraph}</p>
          ))}
        </div>
      </motion.div>
    </motion.div>
  );
}

export function AgreementsPage() {
  const navigate = useNavigate();
  const { user, loading, refreshUser } = useAuth();

  const [accepted, setAccepted] = useState<Set<Key>>(new Set());
  const [open, setOpen] = useState<PolicyDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const toggle = (key: Key, on: boolean) =>
    setAccepted((prev) => {
      const next = new Set(prev);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });

  const allAccepted = accepted.size === ALL_KEYS.length;

  const submit = async () => {
    setError(null);
    setBusy(true);
    try {
      await api.acceptPolicies({
        usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
        privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
        sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
        ownershipAttestation: true,
      });
      await refreshUser();
      navigate(await pathAfterAgreements());
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <FlowShell step={3}>
        <Loading />
      </FlowShell>
    );
  }
  if (!user) return <Navigate to={START_PATH} state={SIGN_IN} replace />;
  // How it works comes first, so nobody agrees before seeing what they agree to.
  if (!user.tutorialCompletedAt)
    return <Navigate to={HOW_IT_WORKS_PATH} replace />;

  return (
    <FlowShell step={3} back={HOW_IT_WORKS_PATH}>
      <Title>Review agreements</Title>

      <div className="rounded-xl border border-line bg-panel px-4 py-2">
        {POLICY_DOCUMENTS.map((doc) => (
          <Checkbox
            key={doc.id}
            checked={accepted.has(doc.id)}
            onChange={(on) => toggle(doc.id, on)}
          >
            {doc.checkLabel}{" "}
            <button
              type="button"
              onClick={(e) => {
                e.preventDefault();
                setOpen(doc);
              }}
              className="underline decoration-dim underline-offset-4 hover:decoration-paper"
            >
              {doc.linkLabel}
            </button>
          </Checkbox>
        ))}
        <Checkbox
          checked={accepted.has("ownership")}
          onChange={(on) => toggle("ownership", on)}
        >
          I have permission to share these sessions and repos, and to license
          tasks made from them
        </Checkbox>
      </div>

      <div className="mt-3 flex items-start justify-between gap-4">
        <p className="text-[13px] text-mute">
          Buyers see nothing until you list your tasks.
        </p>
        {!allAccepted && (
          <TextButton
            className="shrink-0"
            onClick={() => setAccepted(new Set(ALL_KEYS))}
          >
            Select all
          </TextButton>
        )}
      </div>

      <div className="mt-8 space-y-3">
        <ErrorText>{error}</ErrorText>
        <Button full disabled={!allAccepted} busy={busy} onClick={submit}>
          Accept agreements
        </Button>
      </div>

      <AnimatePresence>
        {open && <DocumentSheet doc={open} onClose={() => setOpen(null)} />}
      </AnimatePresence>
    </FlowShell>
  );
}
