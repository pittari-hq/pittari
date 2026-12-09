# Pittari AWS Backend Integration & API Contract

Both the Python CLI (`cli/src/pittari/client.py`) and the React frontend (`web/src/api/awsHttpBackend.ts`) are built against a single, clean AWS-native REST + S3-presigned-URL contract.

---

## Recommended AWS Architecture

| Layer | AWS Service | Responsibility |
| :--- | :--- | :--- |
| **Auth** | Amazon Cognito (User Pools + Hosted/Custom UI + GitHub OIDC) | Seller sign-up, login, JWT access tokens, email verification |
| **API** | Amazon API Gateway (HTTP API) + AWS Lambda (or ECS Fargate) | Control plane: upload init/complete, claim, policies, repo grants, listings, deletion |
| **Blob Storage** | Amazon S3 (KMS-encrypted, private buckets, lifecycle rules) | Phase-1 `.pittari.tar.zst` bundles, Phase-2 `.repo.tar.zst` git bundles, anonymized sample artifacts |
| **Database** | Amazon Aurora PostgreSQL (or DynamoDB) | Users, signed policy versions, listings, repos, extracted tasks, buyer samples, inquiries |
| **Processing Pipeline** | Amazon SQS + AWS Step Functions + ECS Fargate / Batch | Unpack bundles, run deep anonymizer, extract RL tasks, synthesize verifiers, compute valuation |
| **Notifications** | Amazon SES | "Listing ready" emails, buyer offer notifications, deletion confirmation receipts |
| **Payouts** | Stripe Connect (called from Lambda) | 80% seller payout within 7 days of completed sale |
| **Frontend Hosting** | Amazon CloudFront + S3 (or Amplify) | Serves `web/dist` with SPA fallback routing |

---

## Environment Configuration

### Web Frontend (`web/.env.production`)
```bash
VITE_API_MODE=aws
VITE_API_BASE_URL=https://api.pittari.dev
VITE_GITHUB_APP_INSTALL_URL=https://github.com/apps/pittari-app/installations/new
```

### CLI (`~/.config/pittari/config.toml` or env vars)
```bash
export PITTARI_API_URL=https://api.pittari.dev
```

---

## REST API Contract (`/v1`)

### 1. Phase-1 Trace Bundle Upload (CLI → AWS)

#### `POST /v1/uploads/init`
Request presigned S3 upload URL for a `.pittari.tar.zst` bundle. Can be called unauthenticated (creates an unclaimed listing tied to a secret `claimToken`).

**Request:**
```json
{
  "bundleSha256": "e3b0c44...",
  "sizeBytes": 1842310,
  "cliVersion": "0.1.0",
  "manifest": {
    "sessionCount": 42,
    "turnCount": 268,
    "repoCount": 4,
    "agents": ["claude-code", "cursor", "antigravity"],
    "secretsRedacted": 17,
    "estimatedRangeUsd": { "min": 1200, "max": 3400 }
  }
}
```

**Response (`201 Created`):**
```json
{
  "uploadId": "upl_01J...",
  "listingId": "lst_01J...",
  "claimToken": "clm_9xK2...",
  "claimUrl": "https://app.pittari.dev/claim/clm_9xK2...",
  "presignedPutUrl": "https://pittari-uploads.s3.amazonaws.com/...",
  "expiresInSeconds": 900
}
```

#### `POST /v1/uploads/:uploadId/complete`
Called by the CLI after uploading bytes directly to S3. Server verifies object existence/size and indexes the manifest summary.

---

### 2. Claim & Auth (Web → AWS / Cognito)

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/v1/claim/:claimToken` | `GET` | Public summary of an unclaimed upload (counts, tools, repos, redaction stats — no raw code/text). |
| `/v1/auth/register` | `POST` | Create account (Cognito SignUp) and return session tokens. |
| `/v1/auth/login` | `POST` | Sign in (Cognito InitiateAuth) and return session tokens. |
| `/v1/auth/me` | `GET` | Current authenticated user profile. |
| `/v1/claim/:claimToken/attach` | `POST` | Attach unclaimed listing to the authenticated user. |

---

### 3. Legal Agreements & Tutorial Gate

#### `POST /v1/listings/:listingId/policies/accept`
Records immutable, versioned, timestamped consent before repo access or processing is allowed.

```json
{
  "usageAgreementVersion": "2026-01",
  "privacyPolicyVersion": "2026-01",
  "sellerLicensingVersion": "2026-01",
  "ownershipAttestation": true
}
```

#### `POST /v1/listings/:listingId/tutorial/complete`
Marks the 5-step onboarding tutorial complete.

---

### 4. Repository Access Grants & Phase-2 Repo Bundle Push

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/v1/listings/:listingId/repos` | `GET` | List all repositories detected in traces, with work-repo safety flags & earnings boost estimates. |
| `/v1/listings/:listingId/repos/:repoFingerprint/grant` | `POST` | Approve a repo (`method: "github_oauth" | "cli_bundle"`). |
| `/v1/listings/:listingId/repos/:repoFingerprint/revoke` | `POST` | Revoke access and purge stored repo bundle from S3. |
| `/v1/listings/:listingId/repos/:repoFingerprint/bundle-init` | `POST` | Called by `pittari push-repos` to get a presigned S3 PUT URL for `<repo>.repo.tar.zst`. |
| `/v1/listings/:listingId/repos/:repoFingerprint/bundle-complete` | `POST` | Verifies S3 upload and marks repo bundle as received. |
| `/v1/listings/:listingId/start-processing` | `POST` | Finalizes repo selection, returns rough earnings estimate, and enqueues Step Functions processing job. |

---

### 5. Listing Dashboard, Buyer Sharing & Hard Deletion

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/v1/listings/:listingId` | `GET` | Full seller listing view: status, earnings estimate, extracted tasks, anonymized buyer samples, sharing status, inquiries. |
| `/v1/listings/:listingId/sharing` | `PATCH` | Toggle explicit buyer-link permission (`{ "allowBuyerLink": true | false }`). |
| `/v1/listings/:listingId` | `DELETE` | **Hard delete:** Immediately purges all S3 objects (traces, git bundles, samples) and database rows, invalidating buyer links. |
| `/v1/buyer/:slug` | `GET` | Public blinded listing view (only when `allowBuyerLink === true`): zero seller PII, dataset scorecard, partial anonymized samples only. |
| `/v1/buyer/:slug/inquiries` | `POST` | Prospective AI lab submits purchase inquiry / offer. |
