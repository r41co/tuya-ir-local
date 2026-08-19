#!/usr/bin/env python3
"""Passive listener for Tuya UDP discovery broadcasts.

Devices beacon every ~5s:
  port 6666 -> protocol 3.1 (plaintext JSON)
  port 6667 -> protocol 3.2/3.3/3.4 (AES-ECB, key = md5("yGAdlopoPVldABfn"))
  port 7000 -> protocol 3.5 (AES-GCM)
The beacon payload carries the device's own "version" field, which is the
authoritative answer to "what protocol version does this thing speak?"
"""
import json
import select
import socket
import sys
import time

import tinytuya

PORTS = (6666, 6667, 7000)
DURATION = int(sys.argv[1]) if len(sys.argv) > 1 else 25

socks = []
for port in PORTS:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("", port))
        s.setblocking(False)
        socks.append((port, s))
    except OSError as e:
        print(f"[!] cannot bind {port}: {e}")

print(f"[*] listening on {[p for p, _ in socks]} for {DURATION}s ...")
seen = {}
deadline = time.time() + DURATION
while time.time() < deadline:
    ready, _, _ = select.select([s for _, s in socks], [], [], 1.0)
    for s in ready:
        port = next(p for p, sk in socks if sk is s)
        data, addr = s.recvfrom(4096)
        try:
            result = tinytuya.decrypt_udp(data)
            payload = json.loads(result)
        except Exception as e:
            print(f"[?] {addr[0]}:{port} undecodable ({e}) raw={data[:64].hex()}")
            continue
        key = (addr[0], port)
        if key in seen:
            continue
        seen[key] = payload
        print(f"\n[+] {addr[0]} via udp/{port}")
        for k, v in payload.items():
            print(f"      {k:<12} = {v}")

print(f"\n[*] done. {len(seen)} unique beacon(s).")
