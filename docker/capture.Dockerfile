# Packet capture sidecar. With collection.capture = sidecar, the harness starts
# this image in the agent container's network namespace
# (--network container:<agent>), so tcpdump sees exactly the agent's traffic.
# This works where the host cannot see Docker's bridge, e.g. Docker running in
# a VM on macOS. Build with `atf build-image`.
FROM debian:bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends tcpdump ethtool \
 && rm -rf /var/lib/apt/lists/*

CMD ["sleep", "infinity"]
