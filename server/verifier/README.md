# Verifier

The only code that reads an upload. The server hands it a job (one upload, its owner's task definitions, maybe a buyer's request) and gets a report back. The check itself is [`cli/src/pittari/verify.py`](../../cli/src/pittari/verify.py), so a session is scored by the same code that made its quote.

| File | What it is |
| :--- | :--- |
| `handler.py` | The Lambda. Fetches the bundle from S3, checks its size and SHA-256, unpacks it, runs the check, invokes the API function with `{"verifierReport": ...}`. |
| `model.py` | The model call: `claude-opus-5-5`, streamed, adaptive thinking, high effort, server-side fallback on a decline. |
| `local.py` | The same check on a laptop. The local server runs it. |
| `Dockerfile` | The Lambda's image. Build context is the repo root. |

## On a laptop

```sh
cli/.venv/bin/python server/verifier/local.py --job job.json --bundle /path/to/bundle.tar.zst
```

Prints the report as JSON, and nothing else, to standard output. Without `ANTHROPIC_API_KEY` it uses a canned reviewer: valid answers that mean nothing, and every criterion met. With the key set it asks the model, which needs `pip install anthropic` in that environment.

## Build and push

From the repo root. `ACCOUNT` and `REGION` are the stack's; the repository has to exist in ECR first.

```sh
REPO=$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/pittari-verifier
TAG=$(git rev-parse --short HEAD)

aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin $ACCOUNT.dkr.ecr.$REGION.amazonaws.com
docker build --platform linux/arm64 --provenance=false -f server/verifier/Dockerfile -t $REPO:$TAG .
docker push $REPO:$TAG
```

Then deploy the stack with `VerifierImage=$REPO:$TAG`. `--provenance=false` keeps the image a single manifest, which is what Lambda accepts.

## What it needs

Set by `server/template.yaml`: `BUCKET`, `API_FUNCTION`, `ANTHROPIC_KEY_PARAMETER` (the name of the SSM SecureString with the Anthropic key), 15 minutes, and enough `/tmp` for a bundle and what it unpacks to (4 GiB and 50,000 files at most).

## What a bundle can't do

A bundle is untrusted. Unpacking refuses absolute paths, `..`, links, devices, a path used twice, and anything past the size and file caps. Git history is fetched into an empty bare repo with no outside configuration and is never checked out. Session text, code and a buyer's criteria reach the model fenced as data, with no tools, so the most they can do is change an answer. That last part lowers the risk of a session talking its way to "met"; it doesn't remove it.
