import { AppShell } from "../components/Shell";
import { POLICY_DOCUMENTS } from "../legal/policies";

const PRIVACY = POLICY_DOCUMENTS.find((doc) => doc.id === "privacy")!;

/** The privacy policy at an address of its own, readable without an account. */
export function PrivacyPage() {
  return (
    <AppShell>
      <article className="mx-auto max-w-2xl">
        <h1 className="font-display text-2xl font-semibold">{PRIVACY.title}</h1>
        <p className="mt-1 font-mono text-xs text-dim">
          Version {PRIVACY.version}
        </p>
        <div className="mt-8 space-y-5 text-[15px] leading-relaxed text-mute">
          {PRIVACY.fullText.map((paragraph) => (
            <p key={paragraph}>{paragraph}</p>
          ))}
        </div>
      </article>
    </AppShell>
  );
}
