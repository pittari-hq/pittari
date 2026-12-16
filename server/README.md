# Pittari server

This server handles accounts for the web app, task definitions and uploads from the `pittari` CLI, and buyers' requests from the first message to the payment. It's public so you can check what happens to your data. It runs on AWS Lambda behind API Gateway and uses one S3 bucket and one DynamoDB table.

## What happens to an upload

1. `pittari upload` signs in first. It shows a link and a short code. You open the link, sign in to the web app and press Allow on the page that shows the same code.
2. The CLI sends the bundle's size, checksum and manifest to the server. The manifest includes counts, repo names, folder names and repo remote URLs.
3. The server returns temporary, presigned S3 URLs. The CLI uses them to send the bundle, which holds your session text, straight to the private bucket.
4. Once every part has arrived, the server marks the upload complete, and it belongs to the account the CLI is signed in to. An upload sent for a buyer's request (`pittari upload --request`) belongs to the task's owner.
5. A CLI from before sign-in prints a link instead. The first account to continue from that link owns the upload, and no other account can claim it. After that, the link shows only counts.
6. Pittari then checks it. A separate function, the verifier, reads the bundle, scores each task with the CLI's own code and judges a buyer's criteria. To do that it sends Anthropic an outline of each session and the code's changes. If a session matches its task definition, the definition gets the verifier's numbers and the Verified mark.

An upload is never shown to a buyer. A buyer receives one only after you accept their offer and they pay, and then from Pittari's team, who review it and remove the secrets and personal details they find.

## What happens to a task definition

A task definition is a short summary of one piece of work, made by the CLI on your computer. It holds no code and no session text. The fields are in [`docs/TASK_DEFINITION.md`](../docs/TASK_DEFINITION.md).

1. The CLI sends up to 20 definitions. No account is needed. The server checks every field and keeps only the ones in that file. A definition that breaks a rule is refused.
2. The server returns a link. Until an account claims it, anyone with the link can read the definitions. After 7 days the link expires, and definitions nobody claimed are deleted.
3. The first account to sign in and claim the definitions owns them, and the link expires: it works once. From then on the definitions are public: each has its own page, and your profile lists your definitions.
4. You can delete a definition. It leaves its page and your profile at once, and its unpaid requests are deleted with it.

Every definition the CLI sends is stored with `verified: false`, whatever it said. Only the verifier's report on an upload changes that.

## What happens to a request

1. A buyer fills in what they need and what they offer on a definition's page. The server keeps their name, email address, criteria, offer and message, and emails them a link.
2. When they open the link, the request is live, and you get an email if your address is confirmed. A request nobody confirms is deleted after 48 hours.
3. You check the task on your machine with `pittari check`, change the project if you want to, and upload it. The verifier's answers appear on the request. Only you see them.
4. You accept or decline. Accepting shares the answers (met or not met, no reasons) with that buyer and lets them pay. It is also your approval to send them the upload once they have paid.
5. Stripe tells the server when the payment is complete. Pittari's team sends the data and pays you the full price, and records both.

Public pages show your username and a profile ID, never your account ID or email address. A username is 3 to 20 lowercase letters, numbers or hyphens, and belongs to one account. An account made before usernames, or with Google, is asked to choose one. Until it does, public pages show the part of its email address before the @.

## How sign-in works

- **Password:** the server stores a salted scrypt hash of it, and emails you a link to confirm your address. Until you open it, you can use the site, and you aren't emailed about requests.
- **Google:** the server asks Google for your email address and account ID. If that email already has a password account and Google hosts the mailbox, the account switches to Google: the password stops working and every session ends.
- **Staying signed in:** your browser holds a random token for up to 30 days, and the server stores only its hash. Signing out ends it on the server too.
- **The CLI:** `pittari upload` shows a link that works for 10 minutes. Signing in on that page and pressing Allow signs the CLI in. Opening the link allows nothing by itself. The CLI then holds its own random token for up to 90 days, and the server stores only its hash. That token only says which account an upload is from. It can't read or change the account.
- **Limits:** 30 sign-in or sign-up tries every 15 minutes per IP address (per /64 for IPv6), and 50 every hour per email address.

## What the server can do with it

Its role in [`template.yaml`](template.yaml) can write S3 objects, add or remove their tags, and list the parts of an unfinished upload. It can't read or delete objects, or list what's in the bucket. It can also read and write single DynamoDB records, write logs, start the verifier and read the secrets it needs for Google sign-in, email and Stripe.

The verifier has its own role. It can read a finished bundle, read its Anthropic key, write logs and send its report to the API function. It can't write to S3 or touch the table.

Downloading a bundle to send to a buyer takes separate read access in Pittari's AWS account.

## What the server keeps

| What | Where | How long |
| :--- | :--- | :--- |
| Bundle and manifest of a finished upload | S3, encrypted, no public access | Until deleted |
| Size, checksum, status, dates, CLI version and token hashes of a finished upload, plus its session, token and file counts, agents, project names and repo remote URLs | DynamoDB | Until deleted |
| Your email address, username, name, password hash or Google account ID, profile ID, sign-up date, which uploads and task definitions are yours, and when you finished the tutorial and accepted each version of the agreements | DynamoDB | Until deleted |
| Unclaimed task definitions and a hash of their claim token | DynamoDB | 7 days |
| Your task definitions, and when each arrived | DynamoDB | Until you delete them |
| The name, email address, criteria, offer and message of each request about a definition, up to 50 per definition, with the verifier's answers and the dates it was accepted, paid, delivered and paid out | DynamoDB | Until you delete the definition, or 48 hours if the buyer never confirms it. A paid request is kept |
| What the verifier found for an upload: which tasks matched, and met or not met for a request's criteria | DynamoDB | With the upload |
| A hash of the link sent to confirm an email address | DynamoDB | 24 hours |
| The IDs of paid sales not yet delivered or paid out, and of accounts that asked for their data to be deleted | DynamoDB | Until done |
| A hash of your sign-in token | DynamoDB | 30 days, or until you sign out |
| A hash of the CLI's sign-in token | DynamoDB | 90 days, or until you sign out of the CLI |
| An unfinished CLI sign-in: hashes of its code and secret, and the account that approved it | DynamoDB | 10 minutes |
| One-time codes for a Google sign-in in progress | DynamoDB | 10 minutes |
| Hashes of your IP address and email address, each with a count of sign-in tries | DynamoDB | Up to 1 hour |
| A hash of your IP address, with a count of the CLI sign-ins it started that hour | DynamoDB | Up to 1 hour |
| An unfinished upload | S3 and DynamoDB | 8 days |
| An upload whose task definitions all came again in a newer upload | S3 and DynamoDB | 1 day after the newer one belongs to your account |
| A SHA-256 hash of your IP address and the date, with that day's upload total | DynamoDB | 2 days |
| A hash of your IP address, with a count of the definition calls or requests it sent that hour | DynamoDB | Up to 1 hour |
| Upload, account, definition and request IDs, sizes, counts, offer amounts, CLI versions, whether you signed up with Google, and error types. Never a name, an email address or anything a buyer wrote | CloudWatch logs | 30 days |

AWS usually deletes expired items within a few days. DynamoDB backups hold deleted records for up to 7 days after that.

When you delete a task definition, the server empties the definition and its requests right away, and DynamoDB clears the empty records later. Backups can hold earlier copies for up to 7 days.

When you ask for your data to be deleted (Settings, Request data deletion), Pittari's team deletes your uploads within 30 days. Deleting your account deletes them too. Either way the files leave S3 a day later.

Email is sent through Resend, payments are taken by Stripe, and the server never sees a card number.

## Code

| File | What it does |
| :--- | :--- |
| [`src/uploads.ts`](src/uploads.ts) | The upload API's rules |
| [`src/accounts.ts`](src/accounts.ts) | The rules for accounts and claiming uploads |
| [`src/cards.ts`](src/cards.ts) | The rules for task definitions and their public pages |
| [`src/requests.ts`](src/requests.ts) | The rules for a buyer's request: confirming, accepting, paying |
| [`src/verification.ts`](src/verification.ts), [`verifier/`](verifier) | Starting Pittari's check of an upload and taking its report, and the function that does the check |
| [`src/email.ts`](src/email.ts), [`src/payments.ts`](src/payments.ts) | Every email the server sends, and Stripe |
| [`src/admin.ts`](src/admin.ts), [`src/deletion.ts`](src/deletion.ts) | The team's queue of paid sales and deletion requests, and deleting an account |
| [`src/app.ts`](src/app.ts) | Which of these answers which path |
| [`local/main.ts`](local/main.ts) | The whole server on a laptop: `make dev-full` |
| [`src/passwords.ts`](src/passwords.ts), [`src/google.ts`](src/google.ts) | Checking a password, and signing in with Google |
| [`src/storage.ts`](src/storage.ts), [`src/accountStorage.ts`](src/accountStorage.ts), [`src/cardStorage.ts`](src/cardStorage.ts), [`src/requestStorage.ts`](src/requestStorage.ts) | Calls to S3 and DynamoDB |
| [`src/lambda.ts`](src/lambda.ts) | The entry point on AWS |
| [`template.yaml`](template.yaml) | The server's AWS resources and permissions |
| `src/main.ts`, `src/server.ts`, `src/github.ts` | Local code for choosing GitHub repos |

## Run your own

You need Node 22.18 or later and the AWS CLI, signed in. From the repo root:

```bash
make deploy-server
```

The command shows the AWS account and region and asks you to confirm. It prints the API URL when it's done. Build the web app with `VITE_API_BASE_URL` set to it, and use it when you run the CLI:

```bash
PITTARI_API_URL=https://your-api-address pittari
```

For a custom domain, get a certificate from AWS Certificate Manager in the API's region. Run the command below, then point a CNAME record at the `DomainTarget` it prints.

```bash
make deploy-server ARGS="ApiDomain=api.example.com CertificateArn=arn:aws:acm:..."
```

Anyone can start an upload without an account. The limits are 5 GB per upload, 20 GB a day per IP address (per /64 for IPv6) and 200 GB a day overall. You can change them in `template.yaml`.

Anyone can send task definitions without an account too. The limits are 20 definitions and 100 KB per call, 30 calls an hour per IP address and 50,000 calls a day overall. An account holds up to 100 definitions. These limits are at the top of `src/cards.ts`. A buyer can send 10 requests an hour per IP address and 5 a day to one email address, and a definition holds up to 50 requests. Those are at the top of `src/requests.ts`.

### Turn on Google sign-in

Without this, people sign in with an email and password.

1. In Google Cloud, create an OAuth client for a web application. Set its redirect URI to your `WebUrl` followed by `/auth/google/callback`.
2. Save the client secret in the region you deploy to. This reads it without showing it:

   ```bash
   printf 'Client secret: ' && IFS= read -rs SECRET && printf '%s' "$SECRET" | aws ssm put-parameter --name /surrender/google-client-secret --type SecureString --value file:///dev/stdin; unset SECRET
   ```

3. Deploy with the client ID and your web app's address, with no slash at the end:

   ```bash
   make deploy-server ARGS="GoogleClientId=YOUR_CLIENT_ID WebUrl=https://app.example.com"
   ```

### Turn on email, payment and checking

Each is off until you set it up, and the rest of the server works without it. Save each secret the way the Google one is saved above, under the name shown.

| What | You need | Secret's name | Deploy with |
| :--- | :--- | :--- | :--- |
| Email | A [Resend](https://resend.com) account with your domain verified | `/pittari/resend-api-key` | `EmailFrom="Pittari <requests@example.com>" TeamEmail=you@example.com AdminEmails=you@example.com` |
| Payment | A Stripe account, and a webhook to `https://YOUR_API/v1/stripe/webhook` for `checkout.session.completed` and `checkout.session.async_payment_succeeded` | `/pittari/stripe-secret-key`, and the webhook's signing secret as `/pittari/stripe-webhook-secret` | `StripeKeyParameter=/pittari/stripe-secret-key` |
| Checking uploads | An Anthropic API key, and the verifier's image in ECR (see [`verifier/`](verifier)) | `/pittari/anthropic-api-key` | `VerifierImage=ACCOUNT.dkr.ecr.REGION.amazonaws.com/pittari-verifier:TAG` |

Without email, nobody hears about a request and a buyer can't confirm one. Without payment, a buyer sees an accepted request and can't pay. Without checking, uploads arrive and nothing is marked Verified.

`AdminEmails` lists who can open `/admin` in the web app, where paid sales and deletion requests wait. An address counts only once its owner has confirmed it.

### Try all of it on your laptop

```bash
make dev-full
```

This runs the same server with nothing in AWS. Accounts and requests are kept in memory, uploads are files under `server/.local/`, each email is written to `server/.local/outbox/` instead of sent, payment is a stand-in page, and the verifier is a Python process with a canned reviewer. Set `ANTHROPIC_API_KEY` to check with the real model, or `STRIPE_SECRET_KEY` (a test key) and `STRIPE_WEBHOOK_SECRET` to pay through Stripe's test mode. Point the CLI at it:

```bash
PITTARI_API_URL=http://localhost:8788 pittari upload
```

### Open an upload

```bash
aws s3 cp --recursive s3://BUCKET/uploads/UPLOAD_ID/ ./UPLOAD_ID/
```

The server checks the bundle's size. Before you use a bundle, compare its SHA-256 from the first command with the one the CLI sent, from the second.

```bash
shasum -a 256 UPLOAD_ID/bundle.tar.zst
```

```bash
aws s3api head-object --bucket BUCKET --key uploads/UPLOAD_ID/bundle.tar.zst --query Metadata.sha256
```
