import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { Download } from "lucide-react";
import { api, type CardClaim } from "../api";
import { useAuth } from "../context/AuthContext";
import { AuthForm } from "../components/AuthForm";
import { CardList } from "../components/CardList";
import { FlowShell } from "../components/Shell";
import {
  Button,
  Command,
  ErrorText,
  errorMessage,
  Loading,
  Title,
} from "../components/ui";
import { downloadCardPngs } from "../lib/cardImage";
import { formatUsdRange, sumEstimates } from "../lib/money";

/** `pittari continue --local-preview` puts its task scorecards in the link when no dev server took them. */
function cardsFromHash(hash: string): string | null {
  return hash.match(/cards=([A-Za-z0-9\-_]+)/)?.[1] ?? null;
}

/**
 * The link the CLI prints after it uploads task scorecards: see them, sign in or create an
 * account, and they join the profile. It works once, and for 7 days at most.
 */
export function ClaimPage() {
  const { token = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { user } = useAuth();

  // undefined while loading, "expired" once it was used or ran out, "broken" when it can't be read.
  const [claim, setClaim] = useState<
    CardClaim | "expired" | "broken" | undefined
  >(undefined);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getCardClaim(token, cardsFromHash(location.hash))
      .then((found) => active && setClaim(found ?? "expired"))
      .catch(() => active && setClaim("broken"));
    return () => {
      active = false;
    };
  }, [token, location.hash]);

  // The profile sends a new account through how it works and the agreements first.
  // Signing in happens on this page too, so a refusal is shown here, not in that form.
  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.attachCardClaim(token);
      navigate("/");
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  if (claim === undefined) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }

  if (claim === "expired" || claim === "broken") {
    return (
      <FlowShell>
        <Title sub="Run this again to get a new link.">
          {claim === "expired"
            ? "This link has expired"
            : "This link doesn't work"}
        </Title>
        <Command text="pittari" />
      </FlowShell>
    );
  }

  const count = claim.cards.length;
  const savePngs = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      await downloadCardPngs(claim.cards);
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };
  const cards = `${count} task scorecard${count === 1 ? "" : "s"}`;

  return (
    <FlowShell split>
      {/* On desktop the list scrolls on the left, and the way to add it stays in view on the right. */}
      <div className="lg:grid lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1fr)_22rem] lg:grid-rows-[auto_minmax(0,1fr)] lg:gap-x-14">
        <div className="lg:col-start-2 lg:row-start-1">
          {user ? (
            <Title>{`Add ${cards}`}</Title>
          ) : (
            <Title sub="Save task cards to your profile, share with others, and get requests from buyers.">
              Create an account
            </Title>
          )}
        </div>

        <div className="mb-8 lg:col-start-1 lg:row-span-2 lg:row-start-1 lg:mb-0 lg:flex lg:min-h-0 lg:flex-col">
          {/* What they come to together stays put above the list. One on its own already says it. */}
          <div className="mb-3 flex flex-wrap items-end justify-between gap-x-4 gap-y-4">
            {count > 1 && (
              <div>
                <div className="font-mono text-[11px] text-dim">
                  Total estimated value · {cards}
                </div>
                <div className="mt-2 whitespace-nowrap font-display text-4xl font-extrabold leading-[0.9] tracking-[-0.02em] tabular-nums text-paper">
                  {formatUsdRange(
                    sumEstimates(claim.cards.map((c) => c.estimate)),
                  )}
                </div>
              </div>
            )}
            <Button
              variant="quiet"
              size="sm"
              busy={saving}
              className="shrink-0"
              onClick={savePngs}
            >
              {!saving && <Download size={14} aria-hidden />}
              {count === 1 ? "Download PNG" : "Download PNGs"}
            </Button>
          </div>
          <div className="mb-3 empty:hidden">
            <ErrorText>{saveError}</ErrorText>
          </div>
          <div className="lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:pb-16 lg:pr-3 lg:[mask-image:linear-gradient(to_bottom,black_calc(100%-3rem),transparent)] lg:[scrollbar-color:var(--color-line)_transparent] lg:[scrollbar-width:thin]">
            <CardList cards={claim.cards} />
          </div>
        </div>

        <div className="lg:col-start-2 lg:row-start-2 lg:overflow-y-auto lg:pb-16 lg:[scrollbar-color:var(--color-line)_transparent] lg:[scrollbar-width:thin]">
          {user ? (
            <div className="space-y-4">
              <p className="text-sm text-mute">
                Signed in as <span className="text-paper">{user.email}</span>
              </p>
              <ErrorText>{error}</ErrorText>
              <Button full busy={busy} onClick={add}>
                Add to my profile
              </Button>
            </div>
          ) : (
            <AuthForm initialMode="register" onDone={add} />
          )}
        </div>
      </div>
    </FlowShell>
  );
}
