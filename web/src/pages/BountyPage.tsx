import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Square } from "lucide-react";
import {
  api,
  type Bounty,
  type BountySubmissionStatus,
  type ExtractedTask,
} from "../api";
import { useAuth } from "../context/AuthContext";
import { AppShell } from "../components/Shell";
import { TaskPicker } from "../components/TaskPicker";
import {
  Button,
  cx,
  ErrorText,
  errorMessage,
  Loading,
  TextButton,
} from "../components/ui";
import { formatUsd } from "../lib/money";
import { SIGN_IN, START_PATH } from "../lib/routes";

export const SUBMISSION_STATUS: Record<
  BountySubmissionStatus,
  { label: string; className: string }
> = {
  in_review: { label: "In review", className: "text-warn" },
  accepted: { label: "Accepted", className: "text-ok" },
  rejected: { label: "Not accepted", className: "text-mute" },
};

/**
 * The seller picks which of the tasks they already have answers the bounty. Nothing
 * is uploaded here.
 */
function Submission({
  bounty,
  onChange,
}: {
  bounty: Bounty;
  onChange: (bounty: Bounty) => void;
}) {
  const [tasks, setTasks] = useState<ExtractedTask[] | null>(null);
  const [picked, setPicked] = useState<ExtractedTask | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .listMyListings()
      .then((listings) => {
        if (!active) return;
        setTasks(listings.flatMap((l) => l.tasks));
      })
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
  }, []);

  const send = async (change: () => Promise<Bounty>) => {
    setBusy(true);
    setError(null);
    try {
      onChange(await change());
      setPicked(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const { submission } = bounty;
  if (submission) {
    const status = SUBMISSION_STATUS[submission.status];
    return (
      <>
        <div className="flex items-center justify-between gap-4 rounded-xl border border-line bg-panel px-4 py-3.5">
          <div>
            <div className="text-sm text-paper">{submission.taskTitle}</div>
            <div className={cx("mt-0.5 text-[13px]", status.className)}>
              {status.label}
            </div>
          </div>
          {submission.status === "in_review" && (
            <TextButton
              disabled={busy}
              onClick={() =>
                send(() => api.withdrawBountySubmission(bounty.id))
              }
            >
              Withdraw
            </TextButton>
          )}
        </div>
        <ErrorText>{error}</ErrorText>
      </>
    );
  }

  if (!tasks) return error ? <ErrorText>{error}</ErrorText> : <Loading />;

  return (
    <>
      <TaskPicker tasks={tasks} value={picked} onChange={setPicked} />
      <div className="mt-4 flex items-center gap-4">
        <Button
          disabled={!picked}
          busy={busy}
          onClick={() =>
            picked && send(() => api.submitBountyTask(bounty.id, picked.id))
          }
        >
          Submit for review
        </Button>
        <ErrorText>{error}</ErrorText>
      </div>
    </>
  );
}

/** One bounty: the task, everything a solution has to meet, and the seller's submission. */
export function BountyPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { user, loading } = useAuth();
  const [bounty, setBounty] = useState<Bounty | null>(null);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      navigate(START_PATH, { replace: true, state: SIGN_IN });
      return;
    }
    let active = true;
    api
      .getBounty(id)
      .then((found) => active && setBounty(found))
      .catch(() => active && navigate("/bounties", { replace: true }));
    return () => {
      active = false;
    };
  }, [id, user, loading, navigate]);

  if (!bounty) {
    return (
      <AppShell>
        <Loading />
      </AppShell>
    );
  }

  return (
    <AppShell>
      <Link
        to="/bounties"
        className="inline-flex items-center gap-1.5 text-[13px] text-mute transition-colors hover:text-paper"
      >
        <ArrowLeft className="size-3.5" aria-hidden />
        Bounties
      </Link>

      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-8">
        <div>
          <div className="text-[13px] text-mute">{bounty.field}</div>
          <h1 className="mt-1 max-w-2xl font-display text-[28px] font-semibold leading-[1.15] tracking-[-0.01em]">
            {bounty.title}
          </h1>
        </div>
        <div className="shrink-0 sm:text-right">
          <div className="font-display text-[28px] font-semibold leading-[1.15] tabular-nums">
            {formatUsd(bounty.rewardUsd)}
          </div>
          <div className="text-[13px] text-mute">Reward</div>
        </div>
      </div>

      <p className="mt-5 max-w-2xl text-[15px] leading-relaxed text-paper/80">
        {bounty.description}
      </p>

      <section className="mt-9">
        <h2 className="mb-2.5 text-[13px] text-mute">Acceptance criteria</h2>
        <ul className="divide-y divide-line rounded-xl border border-line bg-panel">
          {bounty.criteria.map((criterion) => (
            <li key={criterion} className="flex items-start gap-3 px-4 py-3.5">
              <Square className="mt-0.5 size-4 shrink-0 text-dim" aria-hidden />
              <span className="text-sm leading-relaxed text-paper">
                {criterion}
              </span>
            </li>
          ))}
        </ul>
      </section>

      <section className="mt-9">
        <h2 className="mb-2.5 text-[13px] text-mute">
          {bounty.submission ? "Your submission" : "Choose a task"}
        </h2>
        <Submission bounty={bounty} onChange={setBounty} />
      </section>
    </AppShell>
  );
}
