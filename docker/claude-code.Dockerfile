# Image the Claude Code agent runs in. Build with `atf build-image`.
# Pin CLAUDE_CODE_VERSION before collecting data; the driver records the
# version reported inside the container on every run.
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates curl nodejs npm procps \
 && rm -rf /var/lib/apt/lists/*

ARG CLAUDE_CODE_VERSION=latest
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force

# Claude Code refuses to skip permission prompts as root, so the agent runs
# as an ordinary user. Its Python environment lives in /opt/venv.
RUN useradd -m -u 1000 agent \
 && python -m venv /opt/venv \
 && /opt/venv/bin/pip install -q --upgrade pip pytest \
 && chown -R agent:agent /opt/venv

COPY atf/prepare/check.py /opt/atf/check.py

# The work tree is bind-mounted and may appear owned by another uid.
RUN git config --system --add safe.directory '*'

ENV PATH=/opt/venv/bin:$PATH \
    DISABLE_AUTOUPDATER=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

USER agent
WORKDIR /work
CMD ["sleep", "infinity"]
