# API contract

The hosted server in [`server/`](../server) implements [Task scorecards](#task-scorecards-cli-and-web), [Upload (CLI)](#upload-cli) and [Accounts and claiming](#accounts-and-claiming-web), except quote requests, and the two `GET` calls in [Listing](#listing-web). The rest isn't built yet, apart from the GitHub App client. This page is the contract the CLI ([`cli/src/pittari/client.py`](../cli/src/pittari/client.py)) and the web app ([`web/src/api/awsHttpBackend.ts`](../web/src/api/awsHttpBackend.ts)) are written against. The types are in [`web/src/api/types.ts`](../web/src/api/types.ts).

Scope: the seller side, from upload to a ready listing. There is no buyer-facing API for listings. Buyers never reach a seller, or a listing, through this API. [Task scorecards](#task-scorecards-cli-and-web) are the one exception: they are public, and a buyer can send a request to a card's owner.

## Rules the backend must keep

1. **Redaction is server-side.** The CLI removes the secrets it recognizes (API keys, tokens, private keys, passwords in known shapes) and nothing else. Treat every bundle as still containing secrets and personal data: encrypt at rest, restrict access, and redact before anything is shown to a buyer.
2. **A task's code comes with its upload.** `pittari upload` sends, for each task scorecard, the git history reachable from its `endCommit`, the commit it started from, uncommitted changes when the checkout is still on `endCommit`, and up to 20 pull requests found for its 30 newest commits, read with the seller's own `gh` sign-in (see [BUNDLE_SPEC.md](BUNDLE_SPEC.md)). The history goes as it is: the CLI names the files with a secret in some version, but can't remove them without rewriting commits. History holds code and secrets that were deleted since, and other people's names and emails. Pull requests, reviews and comments hold GitHub usernames and what people wrote. Rule 1 covers all of it: redact secrets, emails, names and usernames before anything is shown to a buyer. The GitHub App below is for whole repos and isn't used by the upload.
3. **Buyers and sellers are never connected.** No endpoint returns a seller's name, email or GitHub login to a buyer, and no endpoint lets a buyer send a message to a seller. Task scorecards are the exception: a card's public page shows its owner's name and profile ID, and takes a request for the owner. It never shows the owner's account ID or full email address. If the owner signed up without a name, the name is the part of their email address before the @.
4. **A listing belongs to one account.** Every `/v1/listings/*` call must check the caller owns the listing. A claim token can be attached once.
5. **Nothing of a task is offered to buyers until its `listed` is true.** It is false on every new task, and the seller sets it task by task.
6. **Agreements come before uploads.** The web app shows how it works, then the agreements, and only then the CLI command. Both are kept on the account. Someone who runs the CLI first goes through the same two steps when they open its link, before any repo can be connected.

## Configuration

```bash
# web/.env.production
VITE_API_MODE=aws
VITE_API_BASE_URL=https://api.pittari.com

# CLI
export PITTARI_API_URL=https://api.pittari.com
```

The CLI refuses any API URL or upload URL that is not `https`, except `localhost` for development.

## Task scorecards (CLI and web)

A task scorecard is a short summary of one piece of work. It becomes public when an account claims it. It holds no code and no session text. Its fields, their rules and every call are in [TASK_SCORECARD.md](TASK_SCORECARD.md). The code and the API paths still call one a card. This section says how the server applies them.

| Endpoint | Method | Who | Notes |
| :--- | :--- | :--- | :--- |
| `/v1/cards` | `POST` | Anyone | `{ cards }`, 1 to 20 cards, at most 100 KB. → 201 `{ claimToken, claimUrl, cardIds }`. A card that breaks a rule gets 400, and the error names the field. Too many calls get 429. |
| `/v1/card-claims/{token}` | `GET` | Anyone with the link | `{ cards }` until an account claims the link. 410 "This link has expired." once it is claimed or 7 days old. 404 with the same words for a link the server doesn't know, which includes one DynamoDB has already deleted. |
| `/v1/card-claims/{token}/attach` | `POST` | Signed in | `{ cards }`. 410 if another account has claimed the link or it is 7 days old. 409 if another account holds any card id in it, or if claiming would put the caller over 100 cards. |
| `/v1/cards` | `GET` | Signed in | The caller's cards, newest first, each with `uploadedAt` and `requestCount`. |
| `/v1/cards/{id}` | `DELETE` | Owner | Deletes the card and its unpaid requests. → `{}`. 409 while a buyer has paid for it and the seller hasn't been paid. |
| `/v1/public/cards/{id}` | `GET` | Anyone | `{ card, owner: { profileId, username } }` |
| `/v1/public/profiles/{profileId}` | `GET` | Anyone | `{ profileId, username, cards }`, newest first. |

- **Checks.** The server builds each card again from the checked fields, so a field that isn't in the contract is never kept. Text is trimmed and can't hold line breaks or control characters.
- **`verified` and `url`.** The server sets `verified` to `false` and `url` to `https://pittari.com` on every card the CLI sends, whatever was sent. Only Pittari's own check of an upload sets `verified` to `true` (see Requests, checking and payment). Sending the card again from the CLI sets it back to `false`.
- **Claim link.** Only the hash of `claimToken` is stored. A link works once, and for 7 days at most. The first account to attach owns the cards, and from then on the link has expired for everyone who opens it. The same account can send the attach call again (a retry) and nothing changes.
- **Same id.** A card with an id the account already holds replaces that card and keeps its requests. A card with an id another account holds is refused with 409, along with the rest of its link.
- **Public.** Only a card an account holds is public. The public calls return 404 for an unclaimed or deleted card.
- **Owner only.** Deleting a card or reading its requests returns the same 404 whether the card is missing or belongs to another account.
- **Requests.** `name` is 1 to 100 characters, `email` must be a valid address, and `message` is 1 to 1,000 characters and can have line breaks.
- **Profile.** Every account has a `profileId`, made with the account. An account from before profiles gets one the next time it signs in or is seen signed in.
- **Logs.** Card ids and counts only. Never a card's text, a request's message or an email address.

## Requests, checking and payment

A buyer asks for the work behind one task scorecard, with their own criteria and a price. The seller checks the task on their machine, uploads it so Pittari can check it too, and accepts or declines. Accepting is the seller's approval to share that upload with that buyer once they pay. The rules are in [`server/src/requests.ts`](../server/src/requests.ts), [`verification.ts`](../server/src/verification.ts), [`payments.ts`](../server/src/payments.ts) and [`admin.ts`](../server/src/admin.ts).

| Path | Method | Who | Does |
| :--- | :--- | :--- | :--- |
| `/v1/public/cards/{id}/requests` | `POST` | Anyone | `{ name, email, criteria, offerUsd, message? }` → 201 `{}`. 1 to 12 criteria of up to 160 characters, a whole-dollar offer from 1 to 100000, a message of up to 1000 characters. The buyer is emailed a link to `/r/{token}`. Kept for 48 hours unless they open it. 429 after 10 requests an hour from one network or 5 a day to one address, or once the card has 50 requests. 502 if the email can't be sent. |
| `/v1/public/requests/{token}` | `GET` | The buyer | `{ title, cardId, seller, message, criteria: [{ text, met }], offerUsd, status, verified, canPay, createdAt }`. `met` and `verified` stay empty until the seller accepts. |
| `/v1/public/requests/{token}/confirm` | `POST` | The buyer | Makes the request live and emails the seller, once. Safe to call every time the page opens. |
| `/v1/public/requests/{token}/checkout` | `POST` | The buyer | → `{ url }`, Stripe's checkout page for the offer. 409 unless accepted and unpaid. 503 until Stripe is set up. |
| `/v1/requests/{id}` | `GET` | The CLI | `{ id, cardId, fingerprint, title, criteria, offerUsd, status }`. Nothing about the buyer. The id (`rq_…`) is only ever shown to the seller. |
| `/v1/cards/{id}/requests` | `GET` | Owner | The card's confirmed requests, oldest first: `{ id, cardId, buyer, message, criteria: [{ text, met }], offerUsd, status, createdAt, checkedAt, acceptedAt, declinedAt, paidAt, paidOutAt }`. |
| `/v1/requests/{id}/accept` | `POST` | Owner | 409 until Pittari has checked an upload for this request. Emails the buyer. |
| `/v1/requests/{id}/decline` | `POST` | Owner | 409 once paid. Emails the buyer. |
| `/v1/stripe/webhook` | `POST` | Stripe | Believed only with Stripe's signature. A paid checkout for the full offer marks the request paid, once, and emails Pittari's team, the seller and the buyer. |
| `/v1/admin/queue` | `GET` | Pittari's team | `{ sales, deletions }`: paid sales waiting to be delivered or paid out, and open deletion requests. 404 for everyone else. |
| `/v1/admin/requests/{id}/delivered`, `/paid-out` | `POST` | Pittari's team | Records each step. Paying out emails the seller. |
| `/v1/admin/deletions/{userId}/done` | `POST` | Pittari's team | Deletes that account's uploads, takes off the Verified marks they earned, and emails the person. |

- **Email first.** A seller hears about a request only after its buyer has opened the link sent to their address. A seller is emailed only at an address they have confirmed: a Google sign-in, or the link sent when a password account is made.
- **What a buyer sees.** Before the seller accepts: the task's title, their own criteria and offer, and the status. After: met or not met for each criterion, and whether the task is verified. Never the reasons, and never sessions or code. Those are sent by Pittari's team after payment.
- **Checking.** When an upload is complete and has an owner, the server starts the verifier with `{ uploadId, bundleSha256, sizeBytes, tasks: [{ cardId, fingerprint }], request? }`. The verifier is a separate function with its own role: it can read that bundle, call Anthropic, and send its report back to the API function. It can't read or write the table. It runs the CLI's own scoring code on the bundle. For each task whose session matches the card's fingerprint, the server replaces the card's `work`, `scores`, `rubric`, `counts`, `estimate` and `reviewedBy` with the verifier's and sets `verified`. The title, summary and acceptance criteria stay as the seller wrote them.
- **An upload for a request** (`requestId` on `POST /v1/uploads`) belongs to the task's owner as soon as it is complete, with no claim link to open, whichever account's CLI sent it. Its report also fills in `met` for each of the request's criteria.
- **Paid means paid.** A request is marked paid only by Stripe's signed call, for the full offer, on a request the seller accepted. After that it can't be declined, its results can't change, and its task and its owner's account can't be deleted until the seller is paid.
- **The price.** The buyer pays the offer. The seller gets it minus Stripe's payment and payout fees. Pittari takes no fee of its own.

## Upload (CLI)

The bundle is sent in parts (S3 multipart upload behind presigned URLs) so a failed upload continues from the last finished part. All calls after the first carry `Authorization: Bearer <uploadToken>`.

### Signing in from the CLI

`pittari upload` signs in first, so each upload belongs to an account as soon as it arrives. The CLI starts a sign-in and shows its link. The person opens it in the web app, signs in, and presses Allow. Opening the link allows nothing by itself, since a link can be sent to anyone: the page shows the short code the terminal shows, made from the link's code, and waits for the click. The CLI asks for its token until then. The rules are in [`server/src/cliSignIn.ts`](../server/src/cliSignIn.ts).

| Endpoint | Method | Who | Notes |
| :--- | :--- | :--- | :--- |
| `/v1/cli/sign-ins` | `POST` | Anyone | → 201 `{ code, secret, url, expiresInSeconds }`. `url` is `<web app>/cli/{code}`. `code` is `cli_…` and `secret` is `cls_…`. A sign-in lasts 10 minutes. 429 after 30 an hour from one network. |
| `/v1/cli/sign-ins/{code}/approve` | `POST` | Signed in to the web app | → `{ name }`, what the account is shown as. The same account can send it again. 409 once another account has approved it. 404 "This link doesn't work." for a code that is unknown or has expired. |
| `/v1/cli/sign-ins/{code}/token` | `POST` | The CLI | `{ secret }` → `{ status: "waiting" }` until someone approves, then `{ status: "approved", token, name }` once. `token` is `clt_…`. 404 for an unknown or expired code, a wrong secret, and every call after the token was given. |
| `/v1/cli/me` | `GET` | `Authorization: Bearer <token>` | → `{ name }`. 401 "Sign in again." once the token has ended. |
| `/v1/cli/sign-out` | `POST` | `Authorization: Bearer <token>` | Ends that token. → `{}`, always. |

- **Only hashes are stored**, of the code, the secret and the token.
- **The token lasts 90 days.** It also ends when the CLI signs out, when the account is deleted, and when every session of the account is ended.
- **The token only says who an upload is from.** `GET /v1/cli/me`, `POST /v1/cli/sign-out` and `POST /v1/uploads` take it. No other call does, so a leaked token can't read or change the account. A web session's token doesn't work in its place either.

### `POST /v1/uploads`

Starts an upload. With `Authorization: Bearer <token>` from a signed-in CLI, the upload belongs to that account as soon as it is complete: Pittari checks it, and it replaces older uploads as below. A token that has ended gets 401 "Sign in again." With no `Authorization` header it creates an unclaimed listing, as CLIs from before sign-in do.

```json
{
  "bundleSha256": "e3b0c44…",
  "sizeBytes": 241803992,
  "cliVersion": "0.1.0",
  "manifest": { "sessionCount": 412, "tokenCount": 31400000, "…": "see BUNDLE_SPEC.md" }
}
```

```json
{
  "uploadId": "upl_01J…",
  "uploadToken": "…",
  "partSizeBytes": 8388608,
  "listingId": "lst_01J…",
  "claimToken": "clm_9xK2…",
  "claimUrl": "https://app.pittari.com/claim/clm_9xK2…"
}
```

The server keeps a checked summary of the manifest: counts, projects, and for each task scorecard its id, `commitCount`, `pullRequestCount` (null when the CLI couldn't look them up) and whether its history came. One upload holds at most 100 task scorecards; more gets HTTP 413.

A task scorecard counts only in the newest upload that holds it, by when the upload was made. Listings leave a replaced task out of older uploads. Once an account gets an upload that leaves an older one holding nothing, the server tags the older upload's bundle and manifest `state=replaced`, and a bucket rule deletes them a day later. The record goes 2 days later.

`uploadToken` authorizes only this upload. `claimUrl` is the link an older CLI prints when the upload finishes, so it must open the web app (`app.pittari.com`). A signed-in CLI gets it too and doesn't need it. `claimToken` must be unguessable: the first account to continue from `claimUrl` owns the listing. An upload over the size limit gets HTTP 413, and one over the daily limit gets 429.

### `POST /v1/uploads/{uploadId}/parts`

```json
{ "partNumbers": [1, 2, 3] }
```

```json
{ "urls": { "1": "https://…", "2": "https://…", "3": "https://…" } }
```

Presigned `UploadPart` URLs. The CLI PUTs each part's bytes and keeps the `ETag` response header. Each URL accepts only the exact length of its part. The CLI asks for at most 10 URLs at a time (the server allows 100), and asks again for a part whose URL has expired (HTTP 403).

### `GET /v1/uploads/{uploadId}`

```json
{
  "status": "uploading",
  "partSizeBytes": 8388608,
  "completedParts": [{ "partNumber": 1, "etag": "\"9b2c…\"" }]
}
```

Called when the CLI resumes. `status` is `uploading`, `complete`, `aborted` or `expired`. A `complete` upload lists every part with an empty `etag`, so a CLI that missed the last reply sends nothing again. For `aborted`, `expired`, or HTTP 403/404/410 the CLI starts a new upload.

### `POST /v1/uploads/{uploadId}/complete`

```json
{
  "bundleSha256": "e3b0c44…",
  "sizeBytes": 241803992,
  "parts": [{ "partNumber": 1, "etag": "\"9b2c…\"" }]
}
```

Completes the multipart upload once every part is there with the right length and ETag. It can be called again safely. The server has no permission to read a bundle, so it checks the size but not the SHA-256, which it saves on the object as `sha256` metadata. Compare it before using a bundle, and do not trust the manifest's counts: recompute them from the bundle.

### What the CLI does on failure

- Retries network errors and HTTP 408, 425, 429, 500, 502, 503, 504 up to 6 times with exponential backoff and jitter.
- Saves each finished part's ETag to `~/.local/state/pittari/uploads/<sha>.json` (mode `0600`). Running `pittari upload` again continues that upload instead of scanning again. `--fresh` starts over.
- An upload that isn't finished within 7 days expires, and what arrived is deleted.

## Accounts and claiming (web)

Calls about an account carry `Authorization: Bearer <accessToken>` and get HTTP 401 once it ends, after 30 days or a sign-out. Too many sign-in tries get 429.

| Endpoint | Method | Notes |
| :--- | :--- | :--- |
| `/v1/auth/register` | `POST` | `{ username, email, password }` → `{ user, accessToken }`. 409 if the username is taken. |
| `/v1/usernames/{username}` | `GET` | `{ available }`. No account needed. 300 calls per 15 minutes per network. |
| `/v1/account/username` | `POST` | `{ username }`, once, for an account that has none. 409 if it's taken or the account already has one. |
| `/v1/auth/login` | `POST` | `{ email, password }` → `{ user, accessToken }` |
| `/v1/auth/google/url` | `POST` | → `{ url }`: Google's consent screen, with a `state` that works once and lasts 10 minutes. The web app remembers it and refuses any other on the way back. Redirect URI: `https://app.pittari.com/auth/google/callback`. Ask for the `openid` and `email` scopes only. |
| `/v1/auth/google` | `POST` | `{ code, state }` → `{ user, accessToken }`. Sign in the account with that Google account ID, creating it the first time. If the email already has a password account, it switches to Google only when Google runs the mailbox (Gmail or Workspace): the password and old sessions stop working. Otherwise 409. |
| `/v1/auth/logout` | `POST` | Ends this session. |
| `/v1/auth/me` | `GET` | Current user: `{ id, profileId, email, username, name, createdAt, policiesAccepted, tutorialCompletedAt, quoteRequestedAt, emailConfirmed, deletionRequestedAt }`. `profileId` is the account's public id, used on task card pages. |
| `/v1/account/email-confirmation` | `POST` | Sends the "Confirm your email" link again, to a signed-in account whose address isn't confirmed. → the user. 3 an hour. |
| `/v1/auth/confirm-email` | `POST` | `{ token }` from that link → `{}`. The link works once, for 24 hours. |
| `/v1/account/deletion-requests` | `POST` | Asks Pittari to delete the sessions and code the account uploaded. → the user, with `deletionRequestedAt` set. Pittari's team is emailed and does it within 30 days. Asking again keeps the first date. |
| `/v1/account/tutorial/complete` | `POST` | The seller finished or skipped "how it works". → the user, with `tutorialCompletedAt` set. |
| `/v1/account/quote-request` | `POST` | Someone whose data isn't code asks for a custom quote. `{ fullName, datasetSize, dataTypes, industries, primaryLanguage, canLicense }` → the user, with `quoteRequestedAt` set. The choices are the strings in [`web/src/data/quoteRequest.ts`](../web/src/data/quoteRequest.ts). Reject an empty name, and an empty `dataTypes` or `industries`. Store it and notify Pittari's team, who reply to the account's email. Once per account: a second call changes nothing. Delete it with the account. |
| `/v1/account/policies/accept` | `POST` | `{ usageAgreementVersion, privacyPolicyVersion, sellerLicensingVersion }` → the user, with `policiesAccepted` set. Store the versions, the time and the user. Return `policiesAccepted: null` again when a version changes. Required before GitHub can be connected. |
| `/v1/claim/{claimToken}` | `GET` | Listing summary for the claim page: counts and projects from the manifest. No session text. 404 until the upload is complete. Once claimed, project names, remotes and the owner are left out. |
| `/v1/claim/{claimToken}/attach` | `POST` | Attach the listing to the signed-in user. Fails if another account already has. |

## Listing (web)

Every endpoint returns the full `Listing`.

| Endpoint | Method | Notes |
| :--- | :--- | :--- |
| `/v1/listings` | `GET` | The caller's listings. `claimToken` is empty, since only its hash is kept. |
| `/v1/listings/{id}` | `GET` | One listing |
| `/v1/listings/{id}/github/install-url` | `POST` | → `{ url }`. See below. |
| `/v1/github/installations` | `POST` | Finish the round trip from GitHub. See below. |
| `/v1/listings/{id}/start-processing` | `POST` | Needs at least one connected repo, or one project with files (`fileCount` > 0). |
| `/v1/listings/{id}/tasks/{taskId}` | `PATCH` | `{ listed }`. Lists one task for buyers, or takes it off. |

## Projects and deletion (web)

A project is one repo, one folder when the sessions ran outside a repo, one Cowork task with no folder, or one service's exported chats. A listing's `projects` holds `{ id, name, remote, onGitHub, sessionCount, tokenCount, fileCount, connected }` for each. `remote` is null when no repo is attached, and only then can `fileCount` be above 0. Every session and every task belongs to exactly one project (`task.projectId`).

The same project can be in several uploads. Give it the same `id` in all of them: match by `remote` when there is one, since the CLI's ids can differ between machines.

| Endpoint | Method | Notes |
| :--- | :--- | :--- |
| `/v1/projects/{id}` | `DELETE` | Delete one project from every upload of the caller's that holds it: its sessions and files, everything copied from its repo (code, history, pull requests, reviews, comments and issues), its tasks, their buyer samples and their bounty submissions. A listing left with no projects is deleted too. One left with nothing connected, no files and no tasks goes back to `pending_repos`. → `{ deletedAt, receiptId }` |
| `/v1/account` | `DELETE` | Delete the caller's account, every listing in it as above, and revoke its access tokens. The web app asks the seller to type "delete my account" first. → `{ deletedAt, receiptId }` |

Both take tasks off sale at once. Licenses buyers already hold are not affected.

## Bounties (web)

Tasks Pittari posts for anyone to solve. The main page lists them in its Bounties tab. The mock serves the ones in [`web/src/data/bounties.ts`](../web/src/data/bounties.ts).

Work for a bounty reaches Pittari the same way as any other task: sessions uploaded with the CLI, and repos connected. Nothing is uploaded on the bounty page. There the seller picks one of the tasks already built from their uploads and submits it for review.

| Endpoint | Method | Notes |
| :--- | :--- | :--- |
| `/v1/bounties` | `GET` | Open bounties → `Bounty[]` |
| `/v1/bounties/{id}` | `GET` | One bounty: `{ id, field, title, description, criteria, rewardUsd, submission }`. `criteria` is the checklist a solution must meet in full. `rewardUsd` is paid once a solution is verified, and is shown on the list and on the bounty. |
| `/v1/bounties/{id}/submission` | `PUT` | `{ taskId }` → the `Bounty`. The task must be one built from the caller's own listing. Replaces a submission still in review, and fails once it has been reviewed. |
| `/v1/bounties/{id}/submission` | `DELETE` | Withdraw a submission still in review → the `Bounty`. |

`submission` is the caller's own: `{ taskId, listingId, taskTitle, status, submittedAt }` or `null`, with `status` one of `in_review`, `accepted` or `rejected`. Nobody sees another seller's submission. Deleting a project removes the submissions of its tasks.

### Estimate

The backend sets `estimate`, always a range: `{ lowUsd, highUsd }`. Responses carry those two amounts only, and nothing that went into them. It is 0 to 0 until there is one, and the web app then shows no figure. Keep the low end conservative: a seller should be surprised by a higher sale, not a lower one.

Prices belong to tasks. A task's `estimate` is what it may sell for. A listing's is what the seller may earn: the initial quote until its tasks are built, then a range based on those tasks, which is 0 to 0 when none were built. Its low end also allows for tasks that never sell, so it is lower than the sum of the tasks' low ends. Projects have no price. `listing.tokenCount` counts tokens in the listing's sessions: those of connected projects, or of every project with a GitHub remote before one is connected.

## Choosing repos with the GitHub App

Sellers choose repos on GitHub's own install screen, where GitHub offers **Only select repositories**. Pittari never asks for access to all of an account's repos, and has no repo picker of its own.

### In this repo

[`server/src/github.ts`](../server/src/github.ts) is the GitHub side of this section, written so a backend can use it as it is. It keeps no state and has no packages to install. It builds the install URL with its signed `state`, checks that the returning GitHub user can reach the installation, lists the installation's repos, reads those repos, and verifies and reads webhooks. What it leaves to the backend is sign-in, storing which installation belongs to which user and listing, storing what was read, and deleting it.

It reads a repo in two ways. Both refuse a repo the seller did not pick, even a public one.

- `clone(installationId, fullName, dir)` copies the repo with its full commit history as a bare Git repo: every branch and tag, and the commits of every pull request at `refs/pull/<number>/head`. It needs `git` 2.32 or later on the machine. Wikis, submodules and Git LFS files are not copied.
- `feedback(installationId, fullName)` yields what people wrote about the code, one record at a time: `issue`, `pull_request`, `comment`, `review`, `review_comment` and `commit_comment`. The fields are in [`server/src/feedback.ts`](../server/src/feedback.ts). Bots are included and marked `isBot`. A review comment keeps the line and commit it was written on, so it can be read against the code in the copy. Commits a branch was force-pushed away from may be missing from the copy. GitHub Discussions are not read.

GitHub allows about 5,000 requests an hour, and reviews take one request per pull request. `feedback` waits when it reaches the limit, so run it in a background job, not inside a web request.

[`server/src/server.ts`](../server/src/server.ts) serves the two endpoints below for local development only. It has no accounts, so it listens on `127.0.0.1` and allows browser requests from the local Pittari web app's origin only.

### App registration

`make github-app` registers a GitHub App with the settings below and saves its keys to `server/.env`. With no arguments it is set up for local development. For a hosted app, pass your own organization and addresses:

```bash
make github-app ARGS="--org your-org --public --web-url https://app.pittari.com --webhook-url https://api.pittari.com/v1/github/webhook"
```

- Repository permissions: **Contents**, **Issues**, **Pull requests** and **Metadata**, all read-only. Nothing else. Contents includes commit history. If you add a permission to an app that is already installed, GitHub asks each seller to approve it first.
- **Request user authorization (OAuth) during installation**: on. GitHub then redirects to the callback URL with a `code`. Exchange it for a user token and check that user's access to the installation.
- Callback URL: `https://app.pittari.com/github/callback`.
- Webhook URL: `https://api.pittari.com/v1/github/webhook`. GitHub sends `installation` and `installation_repositories` events for this app without a separate subscription, so a listing follows changes made in GitHub's settings. Verify `X-Hub-Signature-256` with the webhook secret and the raw request body before updating a listing.

### Flow

1. The web app opens a new tab, which calls `POST /v1/listings/{id}/github/install-url`. The backend returns `https://github.com/apps/<app-slug>/installations/new?state=<state>`, where `state` is a signed, short-lived value bound to the user and the listing. Until the seller has come back from GitHub once, it returns `https://github.com/login/oauth/authorize?client_id=…&state=<state>` instead (see "Finding connected accounts").
2. The seller picks an account and repositories on GitHub and installs. GitHub installs an app on one account at a time, so a seller with repos in several accounts does this once for each.
3. GitHub redirects to `/github/callback?code=…&installation_id=…&setup_action=install&state=…`. `setup_action` is `install`, `update` or `request` (an organization member asked an owner to approve; nothing is installed yet, and the web app shows that).
4. The web app posts those values to `POST /v1/github/installations`:

   ```json
   { "installationId": "12345678", "setupAction": "install", "state": "…", "code": "…" }
   ```

5. The backend must:
   - verify `state` and that it belongs to the signed-in user;
   - exchange `code` for a user access token and confirm `installationId` is in `GET /user/installations`. GitHub warns that `installation_id` in this redirect can be spoofed, so it must not be trusted on its own;
   - list the installation's repositories (`GET /installation/repositories`), match them to the listing's projects by `remote`, and set `connected` on the projects that belong to **that account**. Leave projects of other accounts as they are;
   - add the installation id and account login to `listing.github`, an array with one entry per account. Replace an entry with the same installation id or login. Return the listing.
6. When `state` is missing (the seller changed repos from GitHub's settings and GitHub redirected back), look the installation up among those already linked to the signed-in user.
7. The web app closes the tab. GitHub doesn't redirect after most changes to an account that already has the app, so the page the seller left also reloads the listing whenever they return to it.

#### Finding connected accounts

GitHub's install page is a dead end for an account that already has the app: it may not send the seller back. So the first trip goes to the authorize URL, where GitHub only confirms who the seller is, and returns straight away if they approved Pittari before. They come back to the same callback with `code` and `state` but no `installation_id`, and the web app posts `installationId: null`. Connect every installation in `GET /user/installations` that owns one of the listing's projects. If that adds nothing, the web app asks for the URL again and gets the install page.

Keep the seller's user token and refresh token from any exchanged `code`, encrypted, on their **account** rather than the listing. Never send them to a browser. Then on each `GET /v1/listings/{id}` while the listing is `pending_repos` or `ready`, list the seller's installations again and update `connected`. That checks repos off without a click when the seller left halfway, added an account on GitHub, or uploaded again. `accounts` in [`server/src/github.ts`](../server/src/github.ts) does this and renews the token. A refresh token works once, so make one renewal at a time per seller and store the new pair. When it fails with 401, forget the tokens, and the next trip goes to the authorize URL again.

A seller can use two GitHub logins. Remember every installation they connected, and don't disconnect one only because the newest login can't see it: ask about it with `refresh`, and disconnect it when that returns null.

Pittari can't pre-select repos for the seller: GitHub's `suggested_target_id` and `repository_ids[]` parameters take numeric ids, and the ids of private repos can't be read before the app is installed.

Projects whose remote is not on github.com, or that have none, have `onGitHub: false` and cannot be connected. One with no remote can still become tasks from the files uploaded with it.

Removing a repo from the installation, or uninstalling the app, must set `connected: false` and delete everything copied from that repo.
