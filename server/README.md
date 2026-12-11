# surrender.AI server

This server handles uploads from the `surrender` CLI. It's public so you can check what happens to yours. It runs on AWS Lambda behind API Gateway and uses one S3 bucket and one DynamoDB table.

## What happens to an upload

1. The CLI sends the bundle's size, checksum and manifest to the server. The manifest includes counts, repo names, folder names and repo remote URLs.
2. The server returns temporary, presigned S3 URLs. The CLI uses them to send the bundle, which holds your session text, straight to the private bucket.
3. Once every part has arrived, the server marks the upload complete and the CLI prints your link.

## What the server can do with it

Its role in [`template.yaml`](template.yaml) can write S3 objects, add or remove their tags, and list the parts of an unfinished upload. It can't read or delete objects, or list what's in the bucket. It can also read and write single DynamoDB records and write logs.

Downloading a bundle takes separate read access in surrender.AI's AWS account.

## What the server keeps

| What | Where | How long |
| :--- | :--- | :--- |
| Bundle and manifest of a finished upload | S3, encrypted, no public access | Until deleted |
| Size, checksum, status and token hashes of a finished upload | DynamoDB | Until deleted |
| An unfinished upload | S3 and DynamoDB | 8 days |
| A SHA-256 hash of your IP address and the date, with that day's upload total | DynamoDB | 2 days |
| Upload IDs, sizes, CLI versions and error types | CloudWatch logs | 30 days |

AWS can take up to 2 more days to delete an expired item. DynamoDB backups hold deleted records for up to 7 days after that.

Turning uploads into tasks isn't part of this server.

## Code

| File | What it does |
| :--- | :--- |
| [`src/uploads.ts`](src/uploads.ts) | The upload API's rules |
| [`src/storage.ts`](src/storage.ts) | Calls to S3 and DynamoDB |
| [`src/lambda.ts`](src/lambda.ts) | The entry point on AWS |
| [`template.yaml`](template.yaml) | The server's AWS resources and permissions |
| `src/main.ts`, `src/server.ts`, `src/github.ts` | Local code for choosing GitHub repos |

## Run your own

You need Node 22.18 or later and the AWS CLI, signed in. From the repo root:

```bash
make deploy-server
```

The command shows the AWS account and region and asks you to confirm. It prints the API URL when it's done. Use that URL when you run the CLI:

```bash
SURRENDER_API_URL=https://your-api-address surrender
```

For a custom domain, get a certificate from AWS Certificate Manager in the API's region. Run the command below, then point a CNAME record at the `DomainTarget` it prints.

```bash
make deploy-server ARGS="ApiDomain=api.example.com CertificateArn=arn:aws:acm:..."
```

Anyone can start an upload without an account. The limits are 5 GB per upload, 20 GB a day per IP address (per /64 for IPv6) and 200 GB a day overall. You can change them in `template.yaml`.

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
