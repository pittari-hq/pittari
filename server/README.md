# Pittari server

This server handles accounts for the web app, and task definitions and uploads from the `pittari` CLI. It's public so you can check what happens to your data. It runs on AWS Lambda behind API Gateway and uses one S3 bucket and one DynamoDB table.

## What happens to an upload

1. The CLI sends the bundle's size, checksum and manifest to the server. The manifest includes counts, repo names, folder names and repo remote URLs.
2. The server returns temporary, presigned S3 URLs. The CLI uses them to send the bundle, which holds your session text, straight to the private bucket.
3. Once every part has arrived, the server marks the upload complete and the CLI prints your link.
4. The first account to continue from that link owns the upload, and no other account can claim it. After that, the link shows only counts.

## What happens to a task definition

A task definition is a short summary of one piece of work, made by the CLI on your computer. It holds no code and no session text. The fields are in [`docs/TASK_DEFINITION.md`](../docs/TASK_DEFINITION.md).

1. The CLI sends up to 20 definitions. No account is needed. The server checks every field and keeps only the ones in that file. A definition that breaks a rule is refused.
2. The server returns a link. Until an account claims it, anyone with the link can read the definitions. After 7 days the link expires, and definitions nobody claimed are deleted.
3. The first account to sign in and claim the definitions owns them, and the link expires: it works once. From then on the definitions are public: each has its own page, and your profile lists your definitions.
4. Anyone can ask to buy the work behind a public definition. The server keeps their name, email address and message. Only you can read them.
5. You can delete a definition. It leaves its page and your profile at once, and its requests are deleted with it.

Every definition says `verified: false`, whatever the CLI sent. Only a check on Pittari's side could change that, and there isn't one yet.

Public pages show your username and a profile ID, never your account ID or email address. A username is 3 to 20 lowercase letters, numbers or hyphens, and belongs to one account. An account made before usernames, or with Google, is asked to choose one. Until it does, public pages show the part of its email address before the @.

## How sign-in works

- **Password:** the server stores a salted scrypt hash of it. It doesn't verify your email address yet.
- **Google:** the server asks Google for your email address and account ID. If that email already has a password account and Google hosts the mailbox, the account switches to Google: the password stops working and every session ends.
- **Staying signed in:** your browser holds a random token for up to 30 days, and the server stores only its hash. Signing out ends it on the server too.
- **Limits:** 30 sign-in or sign-up tries every 15 minutes per IP address (per /64 for IPv6), and 50 every hour per email address.

## What the server can do with it

Its role in [`template.yaml`](template.yaml) can write S3 objects, add or remove their tags, and list the parts of an unfinished upload. It can't read or delete objects, or list what's in the bucket. It can also read and write single DynamoDB records, write logs and, when Google sign-in is on, read its client secret.

Downloading a bundle takes separate read access in Pittari's AWS account.

## What the server keeps

| What | Where | How long |
| :--- | :--- | :--- |
| Bundle and manifest of a finished upload | S3, encrypted, no public access | Until deleted |
| Size, checksum, status, dates, CLI version and token hashes of a finished upload, plus its session, token and file counts, agents, project names and repo remote URLs | DynamoDB | Until deleted |
| Your email address, username, name, password hash or Google account ID, profile ID, sign-up date, which uploads and task definitions are yours, and when you finished the tutorial and accepted each version of the agreements | DynamoDB | Until deleted |
| Unclaimed task definitions and a hash of their claim token | DynamoDB | 7 days |
| Your task definitions, and when each arrived | DynamoDB | Until you delete them |
| The name, email address and message of each request about a definition, up to 50 per definition | DynamoDB | Until you delete the definition |
| A hash of your sign-in token | DynamoDB | 30 days, or until you sign out |
| One-time codes for a Google sign-in in progress | DynamoDB | 10 minutes |
| Hashes of your IP address and email address, each with a count of sign-in tries | DynamoDB | Up to 1 hour |
| An unfinished upload | S3 and DynamoDB | 8 days |
| An upload whose task definitions all came again in a newer upload | S3 and DynamoDB | 1 day after the newer one is claimed |
| A SHA-256 hash of your IP address and the date, with that day's upload total | DynamoDB | 2 days |
| A hash of your IP address, with a count of the definition calls or requests it sent that hour | DynamoDB | Up to 1 hour |
| Upload, account and definition IDs, sizes, counts, CLI versions, whether you signed up with Google, and error types | CloudWatch logs | 30 days |

AWS usually deletes expired items within a few days. DynamoDB backups hold deleted records for up to 7 days after that.

When you delete a task definition, the server empties the definition and its requests right away, and DynamoDB clears the empty records later. Backups can hold earlier copies for up to 7 days.

Turning uploads into tasks isn't part of this server.

## Code

| File | What it does |
| :--- | :--- |
| [`src/uploads.ts`](src/uploads.ts) | The upload API's rules |
| [`src/accounts.ts`](src/accounts.ts) | The rules for accounts and claiming uploads |
| [`src/cards.ts`](src/cards.ts) | The rules for task definitions, their public pages and requests |
| [`src/passwords.ts`](src/passwords.ts), [`src/google.ts`](src/google.ts) | Checking a password, and signing in with Google |
| [`src/storage.ts`](src/storage.ts), [`src/accountStorage.ts`](src/accountStorage.ts), [`src/cardStorage.ts`](src/cardStorage.ts) | Calls to S3 and DynamoDB |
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

Anyone can send task definitions without an account too. The limits are 20 definitions and 100 KB per call, 30 calls an hour per IP address and 50,000 calls a day overall. A buyer can send 10 requests an hour per IP address. An account holds up to 100 definitions. These limits are at the top of `src/cards.ts`.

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
