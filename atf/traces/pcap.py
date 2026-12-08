"""Read a pcap and split it into TCP flows labeled by TLS server name (SNI).

Only what a passive on-path observer sees is used: IP/TCP headers, packet
timing, payload lengths, and the unencrypted server name in the TLS
ClientHello. Packets with no TCP payload (pure ACKs) are dropped.
UDP/443 (QUIC) flows are reported but not used.
"""
from __future__ import annotations

import socket
import struct
from dataclasses import dataclass, field

import dpkt


@dataclass
class Flow:
    client: tuple
    server: tuple
    sni: str | None = None
    times: list = field(default_factory=list)
    sizes: list = field(default_factory=list)   # + client->server, - server->client

    @property
    def bytes_up(self):
        return sum(s for s in self.sizes if s > 0)

    @property
    def bytes_down(self):
        return -sum(s for s in self.sizes if s < 0)


def parse_sni(payload: bytes) -> str | None:
    """Server name from a TLS ClientHello, or None."""
    try:
        if len(payload) < 43 or payload[0] != 0x16 or payload[5] != 0x01:
            return None
        p = 9                      # record header (5) + handshake header (4)
        p += 2 + 32                # client version + random
        sid_len = payload[p]; p += 1 + sid_len
        cs_len = struct.unpack("!H", payload[p:p + 2])[0]; p += 2 + cs_len
        cm_len = payload[p]; p += 1 + cm_len
        ext_total = struct.unpack("!H", payload[p:p + 2])[0]; p += 2
        end = min(len(payload), p + ext_total)
        while p + 4 <= end:
            etype, elen = struct.unpack("!HH", payload[p:p + 4]); p += 4
            if etype == 0:         # server_name
                q = p + 2          # list length
                if payload[q] == 0:
                    nlen = struct.unpack("!H", payload[q + 1:q + 3])[0]
                    return payload[q + 3:q + 3 + nlen].decode("ascii", "replace")
            p += elen
    except (IndexError, struct.error):
        return None
    return None


def _ip_str(raw: bytes) -> str:
    return socket.inet_ntop(socket.AF_INET6 if len(raw) == 16 else socket.AF_INET, raw)


def read_flows(path: str, server_ports=(443,)) -> tuple[list[Flow], dict]:
    flows: dict[tuple, Flow] = {}
    other = {"quic_packets": 0, "non_tls_packets": 0, "packets": 0}
    with open(path, "rb") as f:
        try:
            reader = dpkt.pcap.Reader(f)
        except ValueError:
            f.seek(0)
            reader = dpkt.pcapng.Reader(f)
        linktype = reader.datalink()
        for ts, buf in reader:
            other["packets"] += 1
            try:
                if linktype == dpkt.pcap.DLT_EN10MB:
                    ip = dpkt.ethernet.Ethernet(buf).data
                elif linktype in (dpkt.pcap.DLT_LINUX_SLL, 113):
                    ip = dpkt.sll.SLL(buf).data
                else:
                    ip = dpkt.ip.IP(buf)
            except (dpkt.UnpackError, dpkt.NeedData):
                continue
            if not isinstance(ip, (dpkt.ip.IP, dpkt.ip6.IP6)):
                continue
            l4 = ip.data
            if isinstance(l4, dpkt.udp.UDP):
                if l4.dport in server_ports or l4.sport in server_ports:
                    other["quic_packets"] += 1
                continue
            if not isinstance(l4, dpkt.tcp.TCP):
                continue
            # Payload length from the IP header, so pcaps truncated to headers
            # (see `truncate`) still give the true sizes.
            if isinstance(ip, dpkt.ip.IP):
                payload_len = ip.len - ip.hl * 4 - l4.off * 4
            else:
                payload_len = ip.plen - l4.off * 4
            if payload_len < 0:
                payload_len = len(l4.data)
            if payload_len == 0:
                continue
            src, dst = (_ip_str(ip.src), l4.sport), (_ip_str(ip.dst), l4.dport)
            if l4.dport in server_ports:
                client, server, sign = src, dst, 1
            elif l4.sport in server_ports:
                client, server, sign = dst, src, -1
            else:
                other["non_tls_packets"] += 1
                continue
            key = (client, server)
            fl = flows.get(key)
            if fl is None:
                fl = flows[key] = Flow(client, server)
            if fl.sni is None and sign > 0:
                fl.sni = parse_sni(bytes(l4.data))
            fl.times.append(ts)
            fl.sizes.append(sign * payload_len)
    return list(flows.values()), other


def matches(sni: str | None, names: list[str]) -> bool:
    if not sni:
        return False
    return any(sni == n or sni.endswith("." + n) for n in names)


def truncate(src: str, dst: str, snaplen: int) -> None:
    """Rewrite a pcap keeping only the first `snaplen` bytes of each packet."""
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        r = dpkt.pcap.Reader(fi)
        w = dpkt.pcap.Writer(fo, snaplen=snaplen, linktype=r.datalink())
        for ts, buf in r:
            w.writepkt(buf[:snaplen], ts)
