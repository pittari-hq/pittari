# Task definitions

A task definition is a short public summary of one piece of work a person did with an AI coding agent.
The CLI makes it on the person's computer from their session history. No code and no session text
is in it.

A definition says what was attempted, what the finished work had to do, which agent and model attempted
it, how the model did, and how large the work was. It never says how the task was completed or what
went wrong along the way.

In code and in the API paths a task definition is still called a card, its first name.

## The definition (JSON)

```json
{
  "schema": "pittari.task-definition/2",
  "id": "tc_4e1f9845f8ca48a5642e4ef8",
  "createdAt": "2026-12-14T19:02:11Z",
  "task": {
    "title": "Add offline sync to a mobile notes app",
    "summary": "Let notes be edited with no connection and merge cleanly when the device is back online.",
    "category": "feature",
    "languages": ["TypeScript", "Swift"],
    "completed": true,
    "acceptanceCriteria": [
      "Notes can be created and edited with no connection",
      "Edits made offline are saved on the device and survive a restart",
      "Changes merge when the device is back online, without losing either side's edits",
      "Sync can be turned off in settings"
    ]
  },
  "agent": {
    "harness": "claude-code",
    "harnessName": "Claude Code",
    "model": "claude-opus-5-5",
    "modelName": "Opus 5.5"
  },
  "work": {
    "linesAdded": 1840,
    "linesRemoved": 312,
    "filesTouched": 27,
    "commits": 6,
    "prompts": 14,
    "minutes": 212,
    "month": "2026-11"
  },
  "scores": {
    "frontierScore": 68,
    "difficulty": 72,
    "specClarity": 64,
    "verifiability": 88,
    "completeness": 75,
    "hours": 25.3
  },
  "rubric": {
    "version": "2026-12-15.3",
    "answers": { "missed_criterion": true, "setup_struggle": false, "over_16h": true, "tests_ran": true }
  },
  "counts": { "corrections": 5, "interruptions": 2, "missedBugs": 4 },
  "estimate": { "lowUsd": 100, "highUsd": 400 },
  "bounty": { "id": "embedded_firmware", "title": "Embedded firmware" },
  "fingerprint": "6b1f0c9d2e4a7b8c5d3e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a1b0c",
  "verified": false,
  "reviewedBy": "claude-code",
  "cliVersion": "0.2.0",
  "url": "https://pittari.com"
}
```

| Field | Rules |
|---|---|
| `id` | `tc_` plus 24 hex characters, from a hash of the agent and the session's first 6 steps. A resumed or forked copy of a session starts the same way, so it gets the same id, and uploading it replaces the older definition. It can't be turned back into the session. |
| `task.title` | 1 to 80 characters. What was attempted. |
| `task.summary` | 0 to 240 characters. The goal only: no approach, no problems met, no file, project, company or person names. |
| `task.category` | `feature`, `bug fix`, `refactor`, `infrastructure`, `data`, `research` or `other`. |
| `task.languages` | Up to 3, most lines first. |
| `task.completed` | `true`, `false`, or `null` when it can't be told. |
| `task.acceptanceCriteria` | 0 to 12 statements, 1 to 160 characters each: what the finished work had to do for the person to accept it. Same limits as the summary: no approach, no names. Written by the reviewing agent. Empty when `reviewedBy` is `rules`. |
| `agent.harness` | The CLI's name for the tool, e.g. `claude-code`, `codex`, `hermes`. `harnessName` is how to show it. |
| `agent.model` | The model id from the session. `modelName` is how to show it. |
| `work.*` | Whole numbers, 0 or more. `month` is `YYYY-MM`. |
| `scores.*` | Whole numbers, 0 to 100, except `hours`: 0 to 10,000, one decimal place. |
| `rubric.version` | The version of the rubric the scores came from, 1 to 40 letters, numbers, dots, dashes and underscores. |
| `rubric.answers` | Up to 64 answers, keyed by question id: `true`, `false` or `null`. Never shown in the web app. |
| `counts.*` | Whole numbers, 0 or more. |
| `estimate` | Whole dollars, `lowUsd` <= `highUsd`. Shown as "Estimated value", always as a range. Never a promise. |
| `bounty` | Only on a task that matched a bounty: its `id`, and its `title` (1 to 60 characters) as it was that day. See [Bounties](#bounties). |
| `fingerprint` | 64 hex characters: a SHA-256 of the session the definition came from. It can't be turned back into the session. It lets a later check confirm the session handed over is the one the definition was made from. |
| `verified` | Always `false` from the CLI. The server stores `false` whatever the CLI sends. Only Pittari's check of an upload makes it `true`. Shown as "Self-reported" while false and "Verified" when true. |
| `reviewedBy` | The agent on the person's machine that wrote the title, summary and acceptance criteria and reviewed the session, or `rules` when none was used. |

## Scores

Every score comes from the rubric, a fixed list of yes/no questions about the session. Each one is a
rubric question. The reviewing agent answers them, and built-in rules fill in missing answers where
they can. Any question still unanswered counts as no.

| Score | Shown as | Meaning |
|---|---|---|
| `difficulty` | Difficulty | How hard the task was for the model. The task itself accounts for 45%. The other 55% reflects how much trouble the model had, which gets full weight only for the newest models: what an older model found hard, a newer one may not. Trouble caused by a broken setup or changing requirements doesn't count. Size alone doesn't count either. |
| `specClarity` | Spec clarity | How clearly the request described what the finished work had to do. |
| `hours` | Expert time | How long a skilled engineer new to the codebase would need to do the work without AI. It's judged by how hard the work is to get right, never by the amount of code. The time the person spent steering the agent is the strongest measured clue in the session. The rubric asks 7 separate questions: would the work take more than 1, 4, 16, 40, 80, 160 or 320 hours? Expert time is the midpoint of the range the answers give. Shown as "45 min", "2.5 h" or "25 h". |
| `verifiability` | Verifiability | How well a program could check the result. It gets credit when tests ran or changed, when the same test failed before the change and passed afterward, and when tests could check the stated requirements. It also gets credit if the project can build and run on a clean machine without the person's secrets or accounts and without live outside services. It drops if a requirement takes human judgment. |
| `completeness` | Completeness | How much of the requested work was finished. Meeting all stated requirements, getting the person's approval of the final result, passing the last test run and committing the changes each add points. Known bugs or failing tests left at the end lower it. |

The CLI uses the session's own record to decide whether tests ran or changed and whether the work was
committed. The record overrides a conflicting rubric answer.

`frontierScore` (shown as FrontierScore) is the headline. Difficulty carries the most weight, followed
by expert time and spec clarity. Expert time counts in full at or above `frontierScore.hoursFull`, set to 320 hours. If the rubric omits this setting, the threshold is 64 hours. Then 2 multipliers apply. The verifiability
multiplier is 0.7 at 0 and 1 at 100. The completeness multiplier is 0.6 at 0 and 1 at 100.

## The rubric

The CLI ships with a copy of the rubric in `cli/src/pittari/rubric.json`. On each run, it asks
pittari.com for the latest with `GET /v1/rubric`. The request has no body or query string, needs no
sign-in and includes no session data. If the CLI can't reach the server within 3 seconds or can't read
the rubric it gets back, it uses the bundled copy. Each task definition records the version used in
`rubric.version`.

The server and the CLI use the same source file. Raise `version` whenever you change a question,
weight or threshold.

## Bounties

A bounty is a kind of work buyers are looking for right now, with the range a task of that kind is
worth. The list is `server/src/bounties.json`, and the server sends it with the rubric as `bounties`:

```json
{
  "id": "embedded_firmware",
  "title": "Embedded firmware",
  "ask": "Is the work mainly developing, testing or debugging firmware for a microcontroller or other embedded hardware?",
  "minFrontierScore": 30,
  "estimate": { "lowUsd": 100, "highUsd": 400 }
}
```

| Field | Rules |
|---|---|
| `id` | Lowercase letters, digits and underscores, up to 40. Not the id of a rubric question. |
| `title` | 1 to 60 characters. Shown beside a matching task. |
| `ask` | A yes/no question about a session, up to 300 characters. Yes means the task matches. |
| `minFrontierScore` | 0 to 100, 0 when left out. A task that scores lower doesn't match. |
| `estimate` | Whole dollars, 1 to 100,000, `lowUsd` <= `highUsd`. |

The reviewing agent answers each bounty's question along with the rubric's, on the person's computer.
A task matches when the answer is yes and its FrontierScore is at least `minFrontierScore`. Its
estimate is then at least the bounty's: each end of the range is the higher of the two. A task that
matches several takes the one worth the most. A bounty never changes a score.

Built-in rules can't tell what kind of work a session is, so a quote made with no reviewing agent
matches no bounty. The bundled rubric has no bounties, so a quote made offline matches none either.
The CLI uses at most 20 and skips any it can't read. Every bounty and its range needs the founder's
OK before it ships, because people see the range as what their work could be worth.

## Which sessions get a task definition

The CLI reads every session, sets aside the ones that changed no code, and ranks the rest using
built-in rules. An installed AI agent reviews sessions in batches of 8, highest-ranked first. The CLI
keeps up to the number of task definitions asked for (5 by default) based on those reviews.

Review stops when a batch leaves the set of kept definitions unchanged, or when there are no sessions
left to review. A low-ranked session may never be reviewed.

A session gets at most one definition, even if it's resumed or forked. While other projects can
contribute, each project can supply up to 2 of the 5 kept definitions and up to 3 sessions per batch
of 8.

### Reviews are saved

Pittari saves an agent's reply only if it can read the reply as an answer. Reviews by the built-in
rules are instant, so Pittari doesn't save them.

On later runs, `pittari quote` reuses a saved reply only if it would send exactly the same request to
the same agent. The session outline, questions, and bounties must all match. The agent reviews a
session again if it continued after the last run or if the questions or bounties changed.

Saved replies stay on this computer in Pittari's state folder. The default location is
`~/.local/state/pittari/reviews`. Up to 2,000 replies are kept, and the ones used longest ago are
deleted first.

`pittari quote --fresh` deletes the saved replies and reviews every session again. Use it after
changing the model your agent uses. Pittari can't detect that change.

## Where the numbers come from

Three steps, kept apart:

1. **Facts** are counted from the session: lines, files, commits, messages, failed steps.
2. **Review**: if the person picks one, an agent already installed on their machine reads an outline of the session and answers the rubric questions. The outline
   goes to that agent's provider on the person's account, and never to Pittari. It writes the title,
   summary and acceptance criteria, and labels each of the person's later messages as a bug report, a correction, a new
   request or something else. Its answers are bounded by the facts: it can't report more
   corrections than there were messages. With no agent, word-matching rules answer instead and
   `reviewedBy` is `rules`.
3. **Scores** are arithmetic on the rubric answers. The same answers and rubric always give the same result.

A definition from the CLI is the person's own claim, so it is marked "Self-reported". To be marked
"Verified", the person runs `pittari upload`, which sends the session and code the definition came
from. Pittari checks that the session matches the definition's `fingerprint` and runs the same three
steps itself, with its own reviewer. The definition then carries Pittari's `work`, `scores`, `rubric`,
`counts` and `estimate`, with `reviewedBy` set to `pittari`. Its title, summary and acceptance
criteria stay as the person wrote them. Sending the definition again from the CLI makes it
"Self-reported" again until the next upload.

## How it looks

The web app draws a definition as a dark tile.

- Dark tile on `#0f1012`, text `#efede7`, muted text `#92949b`, lines `#2b2d32`, accent `#9aa8ff`.
- Top left, monospace: harness and model, e.g. `Claude Code · Opus 5.5`.
  Top right, a small outlined label: `SELF-REPORTED`, or `VERIFIED` in green.
- Left: the languages in small monospace, then the title, large, in the display face.
  Under it the summary, muted. The category is not shown.
- Lower left: "Estimated value" and the range, e.g. `$80 - $280`.
  Bottom left, monospace: `+1,840` in green, `−312` in red, then `27 files  ·  6 commits`.
- Right: "FrontierScore" and the score as one very large number in the accent color, with a 50-tick scale
  under it lit up to the score. Then five thin bars with a label and number each: Difficulty,
  Spec clarity, Expert time shown in hours, Verifiability and Completeness.
- Bottom right: the Pittari mark and `pittari.com`. Always present.

## API

All bodies are JSON. Errors are `{ "error": "..." }`.

| Call | Who | Does |
|---|---|---|
| `GET /v1/rubric` | anyone (the CLI) | The latest rubric, the same JSON as `cli/src/pittari/rubric.json`, plus `bounties`: the open [bounties](#bounties). |
| `POST /v1/cards` | anyone (the CLI) | Body `{ "cards": [card, ...] }`, 1 to 20 definitions. Stores them unclaimed for 7 days. Replies `201 { "claimToken": "ccl_...", "claimUrl": "<web>/claim/ccl_...", "cardIds": [...] }`. |
| `GET /v1/card-claims/{token}` | anyone with the link | `{ "cards": [card, ...] }` while no account has claimed them. The link works once and for 7 days at most: after either, 410 `{ "error": "This link has expired." }`. |
| `POST /v1/card-claims/{token}/attach` | signed in | Gives the definitions to this account. Replies `{ "cards": [...] }`. 410 if the link has expired (another account used it, or 7 days passed). 409 if another account holds one of the ids. An id the account already has is replaced. |
| `GET /v1/cards` | signed in | The account's definitions, newest first: `[{ ...card, "uploadedAt": "...", "requestCount": 0 }]` |
| `DELETE /v1/cards/{id}` | owner | Deletes the definition and its requests. |
| `GET /v1/cards/{id}/requests` | owner | `[{ "id", "name", "email", "message", "createdAt" }]` |
| `GET /v1/public/cards/{id}` | anyone | `{ "card": card, "owner": { "profileId": "...", "username": "..." } }` |
| `GET /v1/public/profiles/{profileId}` | anyone | `{ "profileId", "username", "cards": [card, ...] }` |
| `POST /v1/public/cards/{id}/requests` | anyone (a buyer) | Body `{ "name", "email", "message" }`. Replies `201 {}`. |

`GET /v1/auth/me` also returns the account's `profileId` and `username`.

A username is 3 to 20 lowercase letters, numbers or hyphens, starting with a letter or number, and belongs to one account. `GET /v1/usernames/{username}` replies `{ "available": true }` to anyone. Sign-up requires one, and `POST /v1/account/username` sets it once for an account that has none. Both reply 409 when the username is taken.

The server checks every definition against the rules above and refuses one that breaks them. It keeps only
the fields listed here.
