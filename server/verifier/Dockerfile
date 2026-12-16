# Pittari's verifier: the Lambda that reads an upload. Build from the repo root:
#
#   docker build --platform linux/arm64 -f server/verifier/Dockerfile -t pittari-verifier .
#
# It holds the CLI's own package, so the check scores a session with the code the quote used.
FROM public.ecr.aws/lambda/python:3.13-arm64

# The task's code arrives as a git bundle. It is fetched into an empty bare repo and never checked out.
RUN dnf install -y git-core && dnf clean all && rm -rf /var/cache/dnf

COPY cli/pyproject.toml cli/README.md cli/LICENSE /opt/pittari/
COPY cli/src /opt/pittari/src
RUN pip install --no-cache-dir pyarrow zstandard anthropic boto3 /opt/pittari && rm -rf /opt/pittari

COPY server/verifier/handler.py server/verifier/model.py ${LAMBDA_TASK_ROOT}/

CMD ["handler.handler"]
