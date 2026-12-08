import json
import socket
import struct

import dpkt
import numpy as np

from atf.traces import pcap as P
from atf.traces.extract import model_trace


def client_hello(sni: str) -> bytes:
    name = sni.encode()
    sni_ext = struct.pack("!HHHBH", 0, len(name) + 5, len(name) + 3, 0, len(name)) + name
    exts = sni_ext + struct.pack("!HH", 0x0017, 0)  # plus an empty extension
    body = (b"\x03\x03" + b"\x00" * 32 + b"\x00" + struct.pack("!H", 2) + b"\x13\x01"
            + b"\x01\x00" + struct.pack("!H", len(exts)) + exts)
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs


def pkt(src, dst, sport, dport, payload=b"", flags=dpkt.tcp.TH_ACK):
    tcp = dpkt.tcp.TCP(sport=sport, dport=dport, flags=flags, data=payload)
    ip = dpkt.ip.IP(src=socket.inet_aton(src), dst=socket.inet_aton(dst), p=dpkt.ip.IP_PROTO_TCP, data=tcp)
    ip.len = len(ip)
    return bytes(dpkt.ethernet.Ethernet(src=b"\x01" * 6, dst=b"\x02" * 6, data=ip))


def write_pcap(path):
    c, api, pypi = "172.18.0.2", "160.79.104.10", "151.101.0.223"
    rows = [
        (0.00, pkt(c, api, 50000, 443, flags=dpkt.tcp.TH_SYN)),
        (0.01, pkt(c, api, 50000, 443, client_hello("api.anthropic.com"))),
        (0.05, pkt(api, c, 443, 50000, b"x" * 1400)),
        (0.06, pkt(c, api, 50000, 443)),                       # pure ACK: ignored
        (0.10, pkt(c, api, 50000, 443, b"y" * 1448)),
        (0.50, pkt(api, c, 443, 50000, b"z" * 120)),
        (0.20, pkt(c, pypi, 50001, 443, client_hello("pypi.org"))),
        (0.30, pkt(pypi, c, 443, 50001, b"w" * 900)),
    ]
    with open(path, "wb") as f:
        w = dpkt.pcap.Writer(f)
        for ts, buf in rows:
            w.writepkt(buf, ts)


def test_sni_and_flows(tmp_path):
    p = tmp_path / "c.pcap"
    write_pcap(p)
    flows, other = P.read_flows(str(p))
    by_sni = {f.sni: f for f in flows}
    assert set(by_sni) == {"api.anthropic.com", "pypi.org"}
    api = by_sni["api.anthropic.com"]
    assert api.sizes[0] > 0 and api.sizes[1] == -1400 and api.sizes[-1] == -120
    assert len(api.sizes) == 4  # handshake + 3 data packets, ACK dropped
    t, s, n = model_trace(flows, ["api.anthropic.com"])
    assert n == 1 and t[0] == 0 and np.all(np.diff(t) >= 0)
    assert s[s < 0].sum() == -1520


def test_truncate_keeps_sizes(tmp_path):
    p, q = tmp_path / "c.pcap", tmp_path / "t.pcap"
    write_pcap(p)
    P.truncate(str(p), str(q), 64)
    full, _ = P.read_flows(str(p))
    cut, _ = P.read_flows(str(q))
    assert sorted(sum(f.sizes) for f in full) == sorted(sum(f.sizes) for f in cut)
    assert all(f.sni is None for f in cut)  # ClientHello is gone; extract keeps SNI separately


def test_sni_suffix_match():
    assert P.matches("api.anthropic.com", ["api.anthropic.com"])
    assert P.matches("eu.api.anthropic.com", ["api.anthropic.com"])
    assert not P.matches("evilapi.anthropic.com.example", ["api.anthropic.com"])
    assert not P.matches(None, ["api.anthropic.com"])
