#!/usr/bin/env python3
"""Drop wedged rfsim clients on the gNB host.

OAI's rfsim server writes IQ to every accepted client. A UE whose container
is removed often never delivers FIN/RST across the satellite path, so the
gNB keeps that TCP and blocks on it. A new UE then completes the handshake
and receives no samples, and registration never starts.

A client is wedged when it has been silent and the gNB is still
retransmitting to it. A new UE that is only waiting for samples is silent
too, but the gNB is not retransmitting to it, so it is left alone.
"""

from __future__ import annotations

import re
import subprocess
import time

RFSIM_PORT = 4043
# A live UE exchanges IQ continuously. Silence plus retransmission means
# the peer is gone. A bent-pipe handover keeps this socket: the next
# satellite's FDL stays pending for about half a minute, then TCP backs
# off before the next probe. 20 s killed that live modem. A removed
# container stays silent for many minutes; three minutes still clears it.
SILENT_MS = 180000
INTERVAL_S = 10

_ADDR = re.compile(r"(?:\[::ffff:(\d+\.\d+\.\d+\.\d+)\]|(\d+\.\d+\.\d+\.\d+)):(\d+)")
_ESTAB = re.compile(
    r"^ESTAB\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)"
)


class Flow:
    def __init__(self, local_ip, local_port, peer_ip, peer_port, send_q, detail):
        self.local_ip = local_ip
        self.local_port = int(local_port)
        self.peer_ip = peer_ip
        self.peer_port = int(peer_port)
        self.send_q = int(send_q)
        self.detail = detail or ""

    def __repr__(self) -> str:
        return (
            f"{self.peer_ip}:{self.peer_port} sendq={self.send_q} "
            f"silent={self.silent_ms}ms"
        )

    @property
    def silent_ms(self) -> int:
        match = re.search(r"\blastrcv:(\d+)", self.detail)
        return int(match.group(1)) if match else 0

    def wedged(self, silent_ms: int = SILENT_MS) -> bool:
        if self.local_port != RFSIM_PORT or self.silent_ms < silent_ms:
            return False
        if self.send_q > 0:
            return True
        if re.search(r"\bbackoff:\d+", self.detail):
            return True
        lost = re.search(r"\blost:(\d+)", self.detail)
        if lost and int(lost.group(1)) > 0:
            return True
        retrans = re.search(r"\bretrans:(\d+)/", self.detail)
        return bool(retrans and int(retrans.group(1)) > 0)


def _split_addr(token: str):
    match = _ADDR.search(token)
    if not match:
        return "", 0
    ip = match.group(1) or match.group(2)
    return ip, int(match.group(3))


def parse_flows(text: str) -> list:
    """Pair each ESTAB row with its following tcp_info line."""
    flows = []
    lines = (text or "").splitlines()
    index = 0
    while index < len(lines):
        match = _ESTAB.match(lines[index].strip())
        detail = ""
        if match and index + 1 < len(lines) and lines[index + 1].startswith((" ", "\t")):
            detail = lines[index + 1].strip()
            index += 1
        if match:
            local_ip, local_port = _split_addr(match.group(3))
            peer_ip, peer_port = _split_addr(match.group(4))
            if local_port == RFSIM_PORT and peer_ip:
                flows.append(
                    Flow(local_ip, local_port, peer_ip, peer_port, match.group(2), detail)
                )
        index += 1
    return flows


def wedged_flows(text: str, silent_ms: int = SILENT_MS) -> list:
    return [flow for flow in parse_flows(text) if flow.wedged(silent_ms)]


def _ss(args: list) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, check=False)


def drop_flow(flow: Flow) -> None:
    print(f"rfsim-reaper: drop wedged client {flow}", flush=True)
    result = _ss(
        [
            "ss", "-K",
            "src", flow.local_ip, "sport", "=", str(flow.local_port),
            "dst", flow.peer_ip, "dport", "=", str(flow.peer_port),
        ]
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        print(f"rfsim-reaper: ss -K failed: {err}", flush=True)


def reap_once() -> int:
    result = _ss(["ss", "-tin", "sport", "=", f":{RFSIM_PORT}"])
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        print(f"rfsim-reaper: ss failed: {err}", flush=True)
        return 0
    doomed = wedged_flows(result.stdout)
    for flow in doomed:
        drop_flow(flow)
    return len(doomed)


def main() -> None:
    print(
        f"rfsim-reaper: watching :{RFSIM_PORT} "
        f"silent>={SILENT_MS}ms interval={INTERVAL_S}s",
        flush=True,
    )
    while True:
        try:
            reap_once()
        except Exception as exc:
            print(f"rfsim-reaper: {exc}", flush=True)
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    main()
