/**
 * What people wrote about the code in a repo: pull requests, reviews, comments and issues.
 *
 * GitHub's records are large and mostly links. This keeps what a person said, who said it,
 * when, and which code they were talking about. The commit ids point into the copy that
 * `GitHubApp.clone` makes, so a comment can be read next to the code it was written on.
 */

interface Written {
  id: number;
  /** GitHub username, or null when the account is gone. */
  author: string | null;
  isBot: boolean;
  /** OWNER, MEMBER, COLLABORATOR, CONTRIBUTOR, NONE and so on: how close the author is to the repo. */
  association: string;
  body: string;
  createdAt: string;
  /** Emoji reactions, with only those someone used: `{ "+1": 2 }`. */
  reactions: Record<string, number>;
}

interface Thread extends Written {
  number: number;
  title: string;
  state: "open" | "closed";
  labels: string[];
  closedAt: string | null;
}

export type Feedback =
  | (Thread & { kind: "issue"; /** completed, not_planned, reopened or null. */ stateReason: string | null })
  | (Thread & { kind: "pull_request"; draft: boolean; baseBranch: string; baseCommit: string; headCommit: string; mergedAt: string | null; mergeCommit: string | null })
  /** A comment in the conversation of an issue or pull request. `number` says which. */
  | (Written & { kind: "comment"; number: number })
  /** A reviewer's verdict on a pull request: approved, changes_requested, commented or dismissed. */
  | (Written & { kind: "review"; number: number; verdict: string; commit: string | null })
  /** A comment on particular lines of a pull request. `line` is null when it is on the whole file. */
  | (Written & { kind: "review_comment"; number: number; reviewId: number | null; replyTo: number | null; path: string; line: number | null; startLine: number | null; side: string | null; commit: string; diff: string })
  /** A comment on a commit, outside any pull request. */
  | (Written & { kind: "commit_comment"; commit: string; path: string | null; line: number | null });

/** A record as GitHub sends it. Only the fields used here, and any can be missing. */
export type Raw = Record<string, any>;

const REACTIONS = ["+1", "-1", "laugh", "hooray", "confused", "heart", "rocket", "eyes"];

/** The number at the end of an API address such as `.../issues/12`. */
const numberIn = (url: string) => Number(url.slice(url.lastIndexOf("/") + 1));

function written(r: Raw): Written {
  return {
    id: r.id,
    author: r.user?.login ?? null,
    isBot: r.user?.type === "Bot",
    association: r.author_association ?? "NONE",
    body: r.body ?? "",
    createdAt: r.created_at ?? r.submitted_at,
    reactions: Object.fromEntries(REACTIONS.filter((k) => r.reactions?.[k] > 0).map((k) => [k, r.reactions[k]])),
  };
}

function thread(r: Raw): Thread {
  return {
    ...written(r),
    number: r.number,
    title: r.title,
    state: r.state,
    labels: (r.labels ?? []).map((l: Raw | string) => (typeof l === "string" ? l : l.name)),
    closedAt: r.closed_at ?? null,
  };
}

export const issue = (r: Raw): Feedback => ({ kind: "issue", ...thread(r), stateReason: r.state_reason ?? null });

export const pullRequest = (r: Raw): Feedback => ({
  kind: "pull_request",
  ...thread(r),
  draft: Boolean(r.draft),
  baseBranch: r.base.ref,
  baseCommit: r.base.sha,
  headCommit: r.head.sha,
  mergedAt: r.merged_at ?? null,
  // On an unmerged pull request this is only GitHub's test merge, which is not kept.
  mergeCommit: r.merged_at ? (r.merge_commit_sha ?? null) : null,
});

export const comment = (r: Raw): Feedback => ({ kind: "comment", ...written(r), number: numberIn(r.issue_url) });

export const review = (r: Raw, number: number): Feedback => ({
  kind: "review",
  ...written(r),
  number,
  verdict: String(r.state).toLowerCase(),
  commit: r.commit_id ?? null,
});

export const reviewComment = (r: Raw): Feedback => ({
  kind: "review_comment",
  ...written(r),
  number: numberIn(r.pull_request_url),
  reviewId: r.pull_request_review_id ?? null,
  replyTo: r.in_reply_to_id ?? null,
  path: r.path,
  // The lines and commit it was written on. GitHub's `line` and `commit_id` move as the branch changes.
  line: r.original_line ?? null,
  startLine: r.original_start_line ?? null,
  side: r.side ?? null,
  commit: r.original_commit_id,
  diff: r.diff_hunk ?? "",
});

export const commitComment = (r: Raw): Feedback => ({
  kind: "commit_comment",
  ...written(r),
  commit: r.commit_id,
  path: r.path ?? null,
  line: r.line ?? null,
});
