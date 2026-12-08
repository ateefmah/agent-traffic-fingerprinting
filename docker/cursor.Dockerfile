# Experimental: image for Cursor's CLI agent. Disabled by default in
# config/experiment.yaml because it needs a paid Cursor plan. Verify the
# install command and CLI flags against Cursor's docs before using it.
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates curl procps \
 && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 agent \
 && python -m venv /opt/venv \
 && /opt/venv/bin/pip install -q --upgrade pip pytest \
 && chown -R agent:agent /opt/venv

COPY atf/prepare/check.py /opt/atf/check.py

USER agent
RUN curl -fsSL https://cursor.com/install | bash
ENV PATH=/home/agent/.local/bin:/opt/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /work
CMD ["sleep", "infinity"]
