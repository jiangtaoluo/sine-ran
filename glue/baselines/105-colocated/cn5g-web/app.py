#!/usr/bin/env python3
"""oai-cn5g lab Web UI: CN / gNB / UE status, NF reset, and UE force-off."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pymysql

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
LAB_PATH = Path(os.environ.get("LAB_JSON", str(ROOT / "lab.json")))
NAS_CLEAR_PATH = Path(os.environ.get("NAS_CLEAR_PATH", str(ROOT / "nas-clear.json")))

MYSQL_HOST = os.environ.get("MYSQL_HOST", "192.168.70.131")
MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))
MYSQL_USER = os.environ.get("MYSQL_USER", "test")
MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "test")
MYSQL_DB = os.environ.get("MYSQL_DB", "oai_db")
AMF_CONTAINER = os.environ.get("AMF_CONTAINER", "oai-amf")
SMF_CONTAINER = os.environ.get("SMF_CONTAINER", "oai-smf")
UPF_CONTAINER = os.environ.get("UPF_CONTAINER", "oai-upf")
UT_SSH_USER = os.environ.get("UT_SSH_USER", "ut")
# Seconds to wait for a restarted NF to report healthy (or running, if it has no healthcheck).
NF_READY_TIMEOUT_SEC = float(os.environ.get("NF_READY_TIMEOUT_SEC", "120"))
GNB_UNIT = os.environ.get("GNB_UNIT", "oai-gnb")
LISTEN_HOST = os.environ.get("LISTEN_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "9999"))
# Hold last known 5GMM across brief AMF-table gaps (dereg → re-reg).
MM_STICKY_SEC = float(os.environ.get("MM_STICKY_SEC", "60"))
# SINE master UtRegistry: where each soft-UE container is attached.
SINE_MASTER_IP = os.environ.get("SINE_MASTER_IP", "192.168.0.101")
SINE_MONGO_URI = os.environ.get("SINE_MONGO_URI", f"mongodb://{SINE_MASTER_IP}:27017")
UT_HOST_TTL_SEC = float(os.environ.get("UT_HOST_TTL_SEC", "5"))

# Core container health probes: (label, docker name). Override via lab.json cn.containers.
_DEFAULT_CN_CONTAINERS: list[tuple[str, str]] = [
    ("AMF", "oai-amf"),
    ("SMF", "oai-smf"),
    ("UPF", "oai-upf"),
    ("DNN", "oai-ext-dn"),
    ("PE", "sine-5g-pe"),
    ("NRF", "oai-nrf"),
    ("UDR", "oai-udr"),
    ("UDM", "oai-udm"),
    ("AUSF", "oai-ausf"),
    ("MySQL", "mysql"),
]

AMF_GNB_ROW_RE = re.compile(
    r"\|\s*\d+\s*\|\s*(Connected|Disconnected|Idle|Unknown)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*([^|]+)\|",
    re.IGNORECASE,
)

_ut_host_lock = threading.Lock()
_ut_host_cache: tuple[float, dict[str, dict[str, Any]], str | None] = (0.0, {}, None)

_mm_sticky_lock = threading.Lock()
# imsi -> (mm_state, monotonic timestamp of last real observation)
_mm_sticky: dict[str, tuple[str, float]] = {}

_access_lock = threading.Lock()
_prime_lock = threading.Lock()
# One docker restart or UE force-off at a time. The HTTP handler blocks until it finishes.
_cn_op_lock = threading.Lock()
_history_primed = False
# imsi -> "CM-CONNECTED" | "CM-IDLE" (last N2 event; survives the short log window)
_cm: dict[str, str] = {}
# (ran_ue_ngap_id, amf_ue_ngap_id) -> imsi, from completed AMF table dumps
_ngap_owner: dict[tuple[int, int], str] = {}
# imsi -> {pdu_id, pdu_ip, pdu_state, ctx}
_pdu: dict[str, dict[str, Any]] = {}
# imsi -> recent air-interface NAS markers, oldest first. Survives the short
# log window the same way CM does. Not a PCAP: only lines the AMF/SMF print
# with a SUPI, plus the auth/SMC lines that follow that SUPI.
_nas: dict[str, list[dict[str, str]]] = {}
_nas_proc_imsi: str | None = None
_nas_last_reg: str | None = None
_nas_dereg_pending = False
_nas_dereg_accept = False
_nas_dereg_ts = ""
_nas_dereg_log = ""
# UTC second of the last NAS clear. Log lines at or before this stay hidden,
# including after a process restart, so the 5s poll does not refill the list.
_nas_cleared_at = ""
_nas_clear_loaded = False
NAS_KEEP = 200
# Role names are filled with the UE name and gNB name when the page is built.
_NAS_FLOW = {
    "Registration Request": ("UE", "AMF", "N1", "UE → gNB → AMF"),
    "Authentication Request": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "Authentication Response": ("UE", "AMF", "N1", "UE → gNB → AMF"),
    "Authentication Reject": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "Security Mode Command": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "Security Mode Complete": ("UE", "AMF", "N1", "UE → gNB → AMF"),
    "Registration Accept": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "Registration Complete": ("UE", "AMF", "N1", "UE → gNB → AMF"),
    "Registration Reject": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "Service Request": ("UE", "AMF", "N1", "UE → gNB → AMF"),
    "Service Reject": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "PDU Session Establishment Request": ("UE", "SMF", "N1", "UE → gNB → AMF → SMF"),
    "PDU Session Establishment Accept": ("SMF", "UE", "N1", "SMF → AMF → gNB → UE"),
    "PDU Session Release": ("SMF", "UE", "N1", "SMF → AMF → gNB → UE"),
    "Deregistration Request": ("UE", "AMF", "N1", "UE → gNB → AMF"),
    "Deregistration Accept": ("AMF", "UE", "N1", "AMF → gNB → UE"),
    "UE Context Release": ("gNB", "AMF", "N2", "gNB → AMF"),
}
# Epoch of the last SMF log slice we folded in. The next read continues from
# there. A fixed 30-minute window drops a release that happened while the
# page was idle, and the in-memory ACTIVE row never clears.
_smf_cursor: float | None = None
# decimal SMF context id (smf_ref) -> imsi
_ctx_owner: dict[int, str] = {}

# Lab defaults matching oai_db.sql seed / OAI softmodem Ki+OPc.
AUTH_METHOD = "5G_AKA"
ENC_PERMANENT_KEY = "fec86ba6eb707ed08905757b1bb44b8f"
PROTECTION_PARAMETER_ID = ENC_PERMANENT_KEY
SEQUENCE_NUMBER = (
    '{"sqn": "000000000000", "sqnScheme": "NON_TIME_BASED", '
    '"lastIndexes": {"ausf": 0}}'
)
AMF = "8000"
ALGORITHM_ID = "milenage"
ENC_OPC_KEY = "C42449363BBAD02B66D16BC975D77CC1"
SERVING_PLMN = "00101"
SINGLE_NSSAI = '{"sst": 1, "sd": "FFFFFF"}'

# Fallback when lab.json is missing. Inventory mirrors sine ut/catalog.json 5G rows.
_DEFAULT_LAB: dict[str, Any] = {
    "identity": {
        "terminal_type": "5G",
        "ue_gw": "gsCQ",
        "ue_gnb": "10.51.1.254",
    },
    "ran": {
        "band": 78,
        "dl_freq_mhz": 3319.68,
        "prb": 24,
        "numerology": 1,
        "channel_model": "AWGN",
        "ploss_db": 20,
        "note": "Mirrors ut/catalog.json common.ran; must match oai-gnb carrier",
    },
    "cn": {
        "dnn": "oai",
        "nssai_sst": 1,
        "amf": "192.168.70.132",
        "smf": "192.168.70.133",
        "upf": "192.168.70.134",
        "dn": "192.168.70.135",
        "gnb_ng": "192.168.70.190",
        "mcc": "001",
        "mnc": "01",
    },
    "inventory": {
            "001010000000001": {
                    "name": "5gG214",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 102.7183,
                    "lat": 25.0389,
                    "alt_m": 1897.0,
                    "has_trajectory": True
            },
            "001010000000101": {
                    "name": "5gCQ01",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.653236,
                    "lat": 30.294622,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000102": {
                    "name": "5gCQ02",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 107.565101,
                    "lat": 30.429055,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000103": {
                    "name": "5gCQ03",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 108.540718,
                    "lat": 29.763095,
                    "alt_m": 10.05,
                    "has_trajectory": False
            }
    },
}


def load_lab() -> dict[str, Any]:
    """Identity / RAN / CN / gnbs lab defaults + IMSI→name inventory."""
    out = {
        "identity": dict(_DEFAULT_LAB["identity"]),
        "ran": dict(_DEFAULT_LAB["ran"]),
        "cn": dict(_DEFAULT_LAB["cn"]),
        "inventory": dict(_DEFAULT_LAB["inventory"]),
        "gnbs": [],
    }
    try:
        raw = json.loads(LAB_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        out["gnbs"] = synthesize_gnbs(out)
        return out
    except (OSError, json.JSONDecodeError) as exc:
        print(f"lab.json load failed: {exc}", flush=True)
        out["gnbs"] = synthesize_gnbs(out)
        return out
    for key in ("identity", "ran", "cn"):
        if isinstance(raw.get(key), dict):
            out[key].update(raw[key])
    inv = raw.get("inventory")
    if isinstance(inv, dict):
        merged = dict(out["inventory"])
        for k, v in inv.items():
            if isinstance(v, dict):
                merged[str(k)] = {**(merged.get(str(k)) or {}), **v}
        out["inventory"] = merged
    gnbs = raw.get("gnbs")
    if isinstance(gnbs, list) and gnbs:
        out["gnbs"] = [g for g in gnbs if isinstance(g, dict)]
    else:
        out["gnbs"] = synthesize_gnbs(out)
    return out


def _local_host_identity() -> tuple[str, str]:
    """Hostname and a best-effort management IPv4 for this cn5g-web host."""
    import socket

    host = socket.gethostname() or "localhost"
    ip = ""
    try:
        # Prefer a non-loopback IPv4 used to reach the default route.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0] or ""
        finally:
            s.close()
    except OSError:
        pass
    if not ip:
        try:
            ip = socket.gethostbyname(host)
        except OSError:
            ip = "127.0.0.1"
    return host, ip


def synthesize_gnbs(lab: dict[str, Any]) -> list[dict[str, Any]]:
    """One gNB row from identity + ran + cn when lab.json has no gnbs[]."""
    ident = lab.get("identity") or {}
    ran = lab.get("ran") or {}
    cn = lab.get("cn") or {}
    host, host_ip = _local_host_identity()
    return [
        {
            "name": "gnbCQ001",
            "kind": "TN",
            "mobility": "fixed",
            "ue_gw": ident.get("ue_gw") or "gsCQ",
            "host": host,
            "host_ip": host_ip,
            "unit": GNB_UNIT,
            "rfsim": ident.get("ue_gnb") or "10.51.1.254",
            "rfsim_port": 4043,
            "gnb_ng": cn.get("gnb_ng") or "192.168.70.190",
            # Same cartographicDegrees as sine gw/catalog.json Facilities/gsCQ
            "lon": 106.48,
            "lat": 29.591,
            "alt_m": 10.05,
            "band": ran.get("band", 78),
            "dl_freq_mhz": ran.get("dl_freq_mhz", 3319.68),
            "prb": ran.get("prb", 24),
            "numerology": ran.get("numerology", 1),
            "channel_model": ran.get("channel_model") or "AWGN",
            "ploss_db": ran.get("ploss_db", 20),
        }
    ]


def _systemd_unit_state(unit: str) -> str:
    try:
        r = subprocess.run(
            ["systemctl", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    state = (r.stdout or "").strip().lower()
    return state or "unknown"


def _nr_softmodem_running() -> bool:
    try:
        r = subprocess.run(
            ["pgrep", "-x", "nr-softmodem"],
            capture_output=True,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def _tcp_port_listening(port: int) -> bool:
    try:
        r = subprocess.run(
            ["ss", "-ltn"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    needle = f":{int(port)}"
    for line in (r.stdout or "").splitlines():
        if "LISTEN" in line and needle in line:
            return True
    return False


def parse_amf_gnb_table(log_text: str) -> dict[str, dict[str, str]]:
    """Map gNB name -> {status, global_id, plmn} from AMF periodic dump."""
    latest: dict[str, dict[str, str]] = {}
    for m in AMF_GNB_ROW_RE.finditer(log_text or ""):
        status, global_id, name, plmn = m.groups()
        latest[name.strip()] = {
            "amf_ng": status.strip(),
            "global_id": global_id.strip(),
            "plmn": plmn.strip(),
        }
    return latest


def fetch_amf_gnb_status() -> dict[str, dict[str, str]]:
    try:
        proc = subprocess.run(
            [
                "docker",
                "logs",
                AMF_CONTAINER,
                "--tail",
                "2000",
                "--since",
                "5m",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return parse_amf_gnb_table(text)


def _cn_container_probes(lab: dict[str, Any]) -> list[tuple[str, str]]:
    raw = (lab.get("cn") or {}).get("containers")
    if not isinstance(raw, list) or not raw:
        return list(_DEFAULT_CN_CONTAINERS)
    out: list[tuple[str, str]] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append((item.strip(), item.strip()))
        elif isinstance(item, dict):
            name = str(item.get("container") or item.get("name") or "").strip()
            label = str(item.get("label") or item.get("id") or name).strip()
            if name:
                out.append((label or name, name))
    return out or list(_DEFAULT_CN_CONTAINERS)


def _classify_container_health(state: str, status: str) -> str:
    """Return ok | starting | unhealthy | down | missing."""
    st = (state or "").strip().lower()
    su = (status or "").strip().lower()
    if not st:
        return "missing"
    if st != "running":
        return "down"
    if "unhealthy" in su:
        return "unhealthy"
    if "health: starting" in su:
        return "starting"
    # healthy, or running without a healthcheck
    return "ok"


def fetch_cn_containers(lab: dict[str, Any]) -> list[dict[str, Any]]:
    """Docker health for AMF / SMF / UPF / DNN / PE / …"""
    probes = _cn_container_probes(lab)
    by_name: dict[str, tuple[str, str]] = {}
    try:
        proc = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        proc = None
    if proc and proc.returncode == 0:
        for line in (proc.stdout or "").splitlines():
            parts = line.split("\t")
            if len(parts) >= 3:
                by_name[parts[0].strip()] = (parts[1].strip(), parts[2].strip())
            elif len(parts) == 2:
                by_name[parts[0].strip()] = (parts[1].strip(), parts[1].strip())
    out: list[dict[str, Any]] = []
    for label, name in probes:
        state, status = by_name.get(name, ("", ""))
        health = _classify_container_health(state, status)
        out.append(
            {
                "label": label,
                "container": name,
                "state": state or "missing",
                "status": status or "not found",
                "health": health,
                "ok": health == "ok",
            }
        )
    return out


def enrich_gnbs(lab: dict[str, Any]) -> list[dict[str, Any]]:
    """Static lab gnbs[] plus live unit / rfsim / AMF NG status."""
    host_default, ip_default = _local_host_identity()
    amf_gnbs = fetch_amf_gnb_status()
    softmodem = _nr_softmodem_running()
    out: list[dict[str, Any]] = []
    for raw in lab.get("gnbs") or []:
        if not isinstance(raw, dict):
            continue
        g = dict(raw)
        name = str(g.get("name") or "gnbCQ001")
        unit = str(g.get("unit") or GNB_UNIT)
        port = int(g.get("rfsim_port") or 4043)
        unit_state = _systemd_unit_state(unit)
        rfsim_listen = _tcp_port_listening(port)
        amf_row = amf_gnbs.get(name) or {}
        if not amf_row:
            # Transition: softmodem may still advertise legacy gnb-rfsim until restart
            for alias in (g.get("amf_name"), "gnb-rfsim"):
                if alias and alias in amf_gnbs:
                    amf_row = amf_gnbs[alias]
                    break
        if not amf_row and len(amf_gnbs) == 1:
            amf_row = next(iter(amf_gnbs.values()))
        amf_ng = amf_row.get("amf_ng") or "—"
        if unit_state == "active" and rfsim_listen:
            status = "running"
        elif softmodem and rfsim_listen:
            status = "running"
        elif unit_state in ("activating", "reloading"):
            status = "starting"
        elif unit_state in ("failed",):
            status = "failed"
        elif unit_state in ("inactive", "dead") or not softmodem:
            status = "stopped"
        else:
            status = "unknown"
        g.update(
            {
                "name": name,
                "host": g.get("host") or host_default,
                "host_ip": g.get("host_ip") or ip_default,
                "unit": unit,
                "unit_state": unit_state,
                "process": softmodem,
                "rfsim_listen": rfsim_listen,
                "amf_ng": amf_ng,
                "global_id": amf_row.get("global_id"),
                "status": status,
            }
        )
        out.append(g)
    return out


def enrich_ue_row(imsi: str, base: dict[str, Any], lab: dict[str, Any]) -> dict[str, Any]:
    """Always fill Name / GW / gNB / RAN / Channel / AMF / lat-lon (lab + inventory)."""
    row = (lab.get("inventory") or {}).get(imsi) or {}
    ident = lab.get("identity") or _DEFAULT_LAB["identity"]
    ran = lab.get("ran") or _DEFAULT_LAB["ran"]
    cn = lab.get("cn") or _DEFAULT_LAB["cn"]
    dnn = base.get("dnn") or cn.get("dnn") or "oai"
    nssai_sst = base.get("nssai_sst")
    if nssai_sst is None:
        nssai_sst = cn.get("nssai_sst")
    lon = row.get("lon")
    lat = row.get("lat")
    alt_m = row.get("alt_m")
    return {
        **base,
        "name": row.get("name") or base.get("name"),
        "terminal_type": ident.get("terminal_type") or "5G",
        "ue_gw": row.get("ue_gw") or ident.get("ue_gw") or "gsCQ",
        "ue_gnb": row.get("ue_gnb") or ident.get("ue_gnb") or "10.51.1.254",
        "band": ran.get("band", 78),
        "dl_freq_mhz": ran.get("dl_freq_mhz", 3319.68),
        "prb": ran.get("prb", 24),
        "numerology": ran.get("numerology", 1),
        "channel_model": ran.get("channel_model") or "AWGN",
        "ploss_db": ran.get("ploss_db", 20),
        "amf": cn.get("amf") or "192.168.70.132",
        "dnn": dnn,
        "nssai_sst": nssai_sst if nssai_sst is not None else 1,
        "lon": lon,
        "lat": lat,
        "alt_m": alt_m,
        "has_trajectory": bool(row.get("has_trajectory")),
    }


def parse_nssai_sst(snssai: str | None) -> int | None:
    if not snssai:
        return None
    try:
        obj = json.loads(snssai) if isinstance(snssai, str) else snssai
        if isinstance(obj, dict) and "sst" in obj:
            return int(obj["sst"])
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return None


def parse_dnn_names(dnn_json: str | None) -> list[str]:
    if not dnn_json:
        return []
    try:
        obj = json.loads(dnn_json)
    except (TypeError, json.JSONDecodeError):
        return []
    if isinstance(obj, dict):
        return [str(k) for k in obj.keys()]
    return []

DNN_TEMPLATE = (
    '{{"oai":{{"pduSessionTypes":{{ "defaultSessionType": "IPV4"}},'
    '"sscModes": {{"defaultSscMode": "SSC_MODE_1"}},'
    '"5gQosProfile": {{"5qi": 6,"arp":{{"priorityLevel": 15,'
    '"preemptCap": "NOT_PREEMPT","preemptVuln":"PREEMPTABLE"}},'
    '"priorityLevel":1}},'
    '"sessionAmbr":{{"uplink":"1000Mbps", "downlink":"1000Mbps"}},'
    '"staticIpAddress":[{{"ipv4Addr": "{ip}"}}]}},'
    '"ims":{{"pduSessionTypes":{{ "defaultSessionType": "IPV4V6"}},'
    '"sscModes": {{"defaultSscMode": "SSC_MODE_1"}},'
    '"5gQosProfile": {{"5qi": 2,"arp":{{"priorityLevel": 15,'
    '"preemptCap": "NOT_PREEMPT","preemptVuln":"PREEMPTABLE"}},'
    '"priorityLevel":1}},'
    '"sessionAmbr":{{"uplink":"1000Mbps", "downlink":"1000Mbps"}}}}}}'
)

IMSI_RE = re.compile(r"^\d{15}$")
ROW_RE = re.compile(
    r"\|\s*\d+\s*\|\s*(5GMM-\S+)\s*\|\s*(\d{15})\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*([^|]+)\|\s*(\S+)\s*\|"
)
STATIC_IP_RE = re.compile(r'"ipv4Addr"\s*:\s*"([^"]+)"')
# SMF assigns the live PDU address (often ignores UDR staticIpAddress).
# The session dump prints "SUPI:" on its own line (not every imsi- URI).
SMF_SUPI_LINE_RE = re.compile(r"SUPI:\s*imsi-(\d{15})")
SMF_CTX_RE = re.compile(r"Generated a SMF Context ID (0x[0-9a-fA-F]+)")
SMF_REF_RE = re.compile(r"smf_ref (\d+), method (modify|release)")
SMF_RETRIEVE_RE = re.compile(r"Retrieve SMF context with SUPI imsi-(\d{15})")
SMF_PDU_ID_RE = re.compile(r"PDU Session ID:\s*(\d+)")
# Session allocation only — do not match SMF pool banner "PAA Ipv4: 10.0.1.2".
SMF_PAA_RE = re.compile(
    r"(?:PAA,\s*Ipv4 Address:|PAA IPv4:|UE IPv4 Address)\s*(\d+\.\d+\.\d+\.\d+)",
    re.IGNORECASE,
)
SMF_RELEASED_MARK = "PDU Session Release SM Context accepted by UPFs"
# Initial registration binds the NAS context; that is CM-CONNECTED on this AMF.
AMF_ASSOC_RE = re.compile(r"Associating SUPI \(imsi-(\d{15})\) with NAS context")
# Re-registration after AN release often skips "Associating SUPI" and only
# updates the UC context / signals connectivity. Treat those as CM-CONNECTED
# so the panel does not stick on CM-IDLE while RRC and PDU are up again.
AMF_UC_UPDATE_RE = re.compile(r"Update UC context, SUPI imsi-(\d{15})")
AMF_CONN_STATUS_RE = re.compile(
    r"Signal the UE Connectivity Status Event notification for SUPI imsi-(\d{15})"
)
AMF_PDU_ESTAB_RE = re.compile(
    r"Handle PDU Session Establishment Request \(SUPI imsi-(\d{15})"
)
# N2 UE context gone. Ids are decimal; the UE table prints the same ids in hex.
AMF_REL_RE = re.compile(
    r"UE Context Release Complete ran_ue_ngap_id \((\d+)\) amf_ue_ngap_id \((\d+)\)"
)
# oai-amf v2.2.x prints these on the N1 path. Identity-bearing lines name the
# SUPI; Authentication / Security Mode / Registration Complete do not, and
# belong to the SUPI from the preceding Associating line.
NAS_REG_ACCEPT_RE = re.compile(
    r"UE \(IMSI (\d{15}), GUTI ([^,]*), current RAN ID (\d+), current AMF ID (\d+)\) "
    r"has been registered to the network"
)
NAS_SVC_RE = re.compile(r"Key for PDU Session context: SUPI imsi-(\d{15})")
NAS_PDU_REQ_RE = re.compile(
    r"Handle PDU Session Establishment Request \(SUPI imsi-(\d{15})"
    r"(?:, PDU Session ID (\d+))?"
)
NAS_DEL_RE = re.compile(r"Deleted nas_context associated SUPI imsi-(\d{15})")
_LOG_TS_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?Z\s+"
)
# One-shot lookback so a CM-IDLE / PDU that happened before this process
# started is still visible. Later polls only replay the short window.
AMF_HISTORY_SINCE = os.environ.get("AMF_HISTORY_SINCE", "6h")
SMF_HISTORY_SINCE = os.environ.get("SMF_HISTORY_SINCE", "6h")


def db():
    return pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DB,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )


def parse_static_ip(dnn_json: str | None) -> str | None:
    if not dnn_json:
        return None
    m = STATIC_IP_RE.search(dnn_json)
    return m.group(1) if m else None


def next_imsi(existing: set[str]) -> str:
    n = 1
    while True:
        cand = f"001010000000{n:03d}"
        if cand not in existing:
            return cand
        n += 1
        if n > 999:
            raise RuntimeError("IMSI pool 001010000000001-999 exhausted")


def next_static_ip(used: set[str]) -> str:
    for host in range(2, 255):
        ip = f"10.0.0.{host}"
        if ip not in used:
            return ip
    raise RuntimeError("static IP pool 10.0.0.2-254 exhausted")


def list_subscriptions() -> list[dict[str, Any]]:
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ueid, authenticationMethod, algorithmId, supi "
                "FROM AuthenticationSubscription ORDER BY ueid"
            )
            auth_rows = cur.fetchall()
            cur.execute(
                "SELECT ueid, servingPlmnid, singleNssai, dnnConfigurations "
                "FROM SessionManagementSubscriptionData"
            )
            sm_by_ue = {r["ueid"]: r for r in cur.fetchall()}
            cur.execute(
                "SELECT ueid, success, timeStamp, authType, servingNetworkName "
                "FROM AuthenticationStatus"
            )
            auth_status = {r["ueid"]: r for r in cur.fetchall()}

    out = []
    for row in auth_rows:
        ueid = row["ueid"]
        sm = sm_by_ue.get(ueid) or {}
        st = auth_status.get(ueid) or {}
        dnn_json = sm.get("dnnConfigurations")
        snssai = sm.get("singleNssai")
        dnns = parse_dnn_names(dnn_json)
        out.append(
            {
                "imsi": ueid,
                "supi": row.get("supi") or ueid,
                "auth_method": row.get("authenticationMethod"),
                "algorithm": row.get("algorithmId"),
                "plmn": sm.get("servingPlmnid"),
                "snssai": snssai,
                "nssai_sst": parse_nssai_sst(snssai),
                "dnn": dnns[0] if dnns else None,
                "dnns": dnns,
                "static_ip": parse_static_ip(dnn_json),
                "auth_ok": bool(st["success"]) if st else None,
                "auth_at": st.get("timeStamp"),
                "auth_type": st.get("authType"),
            }
        )
    return out


def add_ue(imsi: str | None) -> dict[str, Any]:
    subs = list_subscriptions()
    existing = {s["imsi"] for s in subs}
    used_ips = {s["static_ip"] for s in subs if s.get("static_ip")}

    if imsi:
        imsi = imsi.strip()
        if not IMSI_RE.match(imsi):
            raise ValueError("imsi must be 15 digits")
        if imsi in existing:
            raise ValueError(f"imsi {imsi} already exists")
    else:
        imsi = next_imsi(existing)

    ip = next_static_ip(used_ips)
    dnn = DNN_TEMPLATE.format(ip=ip)

    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO AuthenticationSubscription "
                    "(ueid, authenticationMethod, encPermanentKey, "
                    "protectionParameterId, sequenceNumber, "
                    "authenticationManagementField, algorithmId, encOpcKey, "
                    "encTopcKey, vectorGenerationInHss, n5gcAuthMethod, "
                    "rgAuthenticationInd, supi) VALUES "
                    "(%s,%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL,NULL,%s)",
                    (
                        imsi,
                        AUTH_METHOD,
                        ENC_PERMANENT_KEY,
                        PROTECTION_PARAMETER_ID,
                        SEQUENCE_NUMBER,
                        AMF,
                        ALGORITHM_ID,
                        ENC_OPC_KEY,
                        imsi,
                    ),
                )
                cur.execute(
                    "INSERT INTO SessionManagementSubscriptionData "
                    "(ueid, servingPlmnid, singleNssai, dnnConfigurations) "
                    "VALUES (%s,%s,%s,%s)",
                    (imsi, SERVING_PLMN, SINGLE_NSSAI, dnn),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return {
        "imsi": imsi,
        "static_ip": ip,
        "plmn": SERVING_PLMN,
        "snssai": json.loads(SINGLE_NSSAI),
        "note": "Ki/OPc match OAI lab defaults; softmodem --uicc0.imsi must use this IMSI",
    }


def delete_ue(imsi: str) -> None:
    if not IMSI_RE.match(imsi):
        raise ValueError("imsi must be 15 digits")
    with db() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM SessionManagementSubscriptionData WHERE ueid=%s",
                    (imsi,),
                )
                cur.execute(
                    "DELETE FROM AuthenticationSubscription WHERE ueid=%s",
                    (imsi,),
                )
                cur.execute(
                    "DELETE FROM AuthenticationStatus WHERE ueid=%s",
                    (imsi,),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    with _mm_sticky_lock:
        _mm_sticky.pop(imsi, None)


def parse_amf_ue_table(log_text: str) -> dict[str, dict[str, str]]:
    """Return UEs from the latest *complete* AMF context dump.

    Each periodic dump starts with a '5GMM State' header and ends with a
    separator line. An empty dump (no UE rows) must clear prior state, so we
    keep only the last finished snapshot — not a merge across dumps.

    Never adopt a trailing incomplete dump: polling mid-print would omit UEs
    not yet printed and flash UNKNOWN.
    """
    latest: dict[str, dict[str, str]] = {}
    current: dict[str, dict[str, str]] | None = None
    for line in log_text.splitlines():
        if "5GMM State" in line and "IMSI" in line:
            current = {}
            continue
        if current is not None and "----" in line and "Index" not in line:
            latest = current
            current = None
            continue
        if current is None:
            continue
        m = ROW_RE.search(line)
        if not m:
            continue
        mm_state, imsi, guti, ran_id, amf_id, plmn, cell_id = m.groups()
        current[imsi] = {
            "mm_state": mm_state,
            "guti": guti,
            "ran_ue_ngap_id": ran_id,
            "amf_ue_ngap_id": amf_id,
            "plmn_amf": plmn.strip(),
            "cell_id": cell_id,
        }
    return latest


def ngap_int(token: str | None) -> int | None:
    """AMF table uses hex (0x12); context-release logs use decimal (18)."""
    if token is None:
        return None
    text = str(token).strip()
    if text in ("", "-", "None", "0"):
        return None
    try:
        return int(text, 0)
    except ValueError:
        return None


def apply_amf_access_log(
    log_text: str,
    cm: dict[str, str],
    ngap_owner: dict[tuple[int, int], str],
) -> None:
    """Fold one AMF log slice into CM state.

    This AMF build does not print a CM column. A RAN UE NGAP ID left in the
    table is not connectivity: deregistered rows keep the old id. CM-CONNECTED
    is NAS associate, UC-context update, connectivity-status notify, or a
    PDU establishment request (N1 is up). CM-IDLE is UE Context Release
    Complete for that UE's current NGAP id pair.
    """
    current: dict[str, dict[str, str]] | None = None
    for line in log_text.splitlines():
        if "5GMM State" in line and "IMSI" in line:
            current = {}
            continue
        if current is not None and "----" in line and "Index" not in line:
            for imsi, row in current.items():
                ran = ngap_int(row.get("ran_ue_ngap_id"))
                amf_id = ngap_int(row.get("amf_ue_ngap_id"))
                if ran is None or amf_id is None:
                    continue
                pair = (ran, amf_id)
                for old, owner in list(ngap_owner.items()):
                    if owner == imsi and old != pair:
                        del ngap_owner[old]
                ngap_owner[pair] = imsi
            current = None
            continue
        if current is not None:
            m = ROW_RE.search(line)
            if m:
                mm_state, imsi, guti, ran_id, amf_id, plmn, cell_id = m.groups()
                current[imsi] = {
                    "ran_ue_ngap_id": ran_id,
                    "amf_ue_ngap_id": amf_id,
                }
                continue
        connected = (
            AMF_ASSOC_RE.search(line)
            or AMF_UC_UPDATE_RE.search(line)
            or AMF_CONN_STATUS_RE.search(line)
            or AMF_PDU_ESTAB_RE.search(line)
        )
        if connected:
            cm[connected.group(1)] = "CM-CONNECTED"
            continue
        rel = AMF_REL_RE.search(line)
        if rel:
            pair = (int(rel.group(1)), int(rel.group(2)))
            imsi = ngap_owner.get(pair)
            if imsi:
                cm[imsi] = "CM-IDLE"


def _line_clock(line: str) -> str:
    m = _LOG_TS_RE.match(line)
    if not m:
        return ""
    return m.group(1)


def _log_excerpt(line: str) -> str:
    m = _LOG_TS_RE.match(line)
    text = (line[m.end():] if m else line).strip()
    return text[:240]


def _push_nas(
    imsi: str,
    name: str,
    detail: str = "",
    ts: str = "",
    log: str = "",
) -> None:
    """Append one NAS marker. Caller holds _access_lock.

    The history replay and the following short window overlap, so the same
    timestamped line must not be stored twice.
    """
    if not imsi or not name:
        return
    _load_nas_clear()
    if _nas_cleared_at and (not ts or ts <= _nas_cleared_at):
        return
    ev = _nas.setdefault(imsi, [])
    if ts and any(
        e["t"] == ts and e["name"] == name and e["detail"] == detail for e in ev
    ):
        return
    if ev and not ts and ev[-1]["name"] == name and ev[-1]["detail"] == detail:
        return
    src, dst, layer, path = _NAS_FLOW.get(name, ("", "", "", ""))
    ev.append(
        {
            "t": ts,
            "name": name,
            "detail": detail,
            "content": detail,
            "src": src,
            "dst": dst,
            "layer": layer,
            "path": path,
            "log": log,
        }
    )
    if len(ev) > NAS_KEEP:
        del ev[:-NAS_KEEP]


def apply_nas_trace(log_text: str) -> None:
    """Fold AMF N1 lines into a short per-UE NAS trace.

    Registration Request is the SUPI bind. Authentication and Security Mode
    follow that SUPI until Registration Accept. Service Request is the line
    that names the SUPI while building Service Accept. A UE-initiated
    deregistration records the request, then Deregistration Accept only when
    the AMF encoded one. A switch-off request deletes the context without
    that buffer. UE Context Release is N2, kept so a CM-IDLE that never sent
    Deregistration Accept is visible. The NGAP pair is taken from the dump
    that was current at that point in the log, so a later registration does
    not hide an earlier release.
    """
    global _nas_proc_imsi, _nas_last_reg, _nas_dereg_pending, _nas_dereg_accept
    global _nas_dereg_ts, _nas_dereg_log
    owners: dict[tuple[int, int], str] = {}
    dump: dict[str, dict[str, str]] | None = None
    for raw in log_text.splitlines():
        line = raw
        ts = _line_clock(raw)
        if "5GMM State" in line and "IMSI" in line:
            dump = {}
            continue
        if dump is not None and "----" in line and "Index" not in line:
            for imsi, row in dump.items():
                ran = ngap_int(row.get("ran_ue_ngap_id"))
                amf_id = ngap_int(row.get("amf_ue_ngap_id"))
                if ran is None or amf_id is None:
                    continue
                pair = (ran, amf_id)
                for old, owner in list(owners.items()):
                    if owner == imsi and old != pair:
                        del owners[old]
                owners[pair] = imsi
            dump = None
            continue
        if dump is not None:
            row = ROW_RE.search(line)
            if row:
                dump[row.group(2)] = {
                    "ran_ue_ngap_id": row.group(4),
                    "amf_ue_ngap_id": row.group(5),
                }
            continue
        assoc = AMF_ASSOC_RE.search(line)
        if assoc:
            _nas_proc_imsi = assoc.group(1)
            _nas_dereg_pending = False
            _nas_dereg_accept = False
            _push_nas(_nas_proc_imsi, "Registration Request", ts=ts, log=_log_excerpt(raw))
            continue
        if "Sending Authentication Request with RAND" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Authentication Request", ts=ts, log=_log_excerpt(raw))
            continue
        if "Authentication successful by network!" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Authentication Response", ts=ts, log=_log_excerpt(raw))
            continue
        if "Create Authentication Reject and send to UE" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Authentication Reject", ts=ts, log=_log_excerpt(raw))
            continue
        if "Start Security Mode Control procedure" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Security Mode Command", ts=ts, log=_log_excerpt(raw))
            continue
        if "Handling Security Mode Complete" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Security Mode Complete", ts=ts, log=_log_excerpt(raw))
            continue
        if "Create Registration Reject and send to UE" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Registration Reject", ts=ts, log=_log_excerpt(raw))
            _nas_proc_imsi = None
            continue
        accepted = NAS_REG_ACCEPT_RE.search(line)
        if accepted:
            imsi = accepted.group(1)
            _nas_last_reg = imsi
            _nas_proc_imsi = None
            _push_nas(
                imsi,
                "Registration Accept",
                detail=(
                    f"GUTI {accepted.group(2).strip()} · "
                    f"RAN UE NGAP ID {accepted.group(3)} · "
                    f"AMF UE NGAP ID {accepted.group(4)}"
                ),
                ts=ts,
                log=_log_excerpt(raw),
            )
            continue
        if "Received Registration Complete message, processing" in line:
            who = _nas_proc_imsi or _nas_last_reg
            if who:
                _push_nas(who, "Registration Complete", ts=ts, log=_log_excerpt(raw))
                if who == _nas_last_reg:
                    _nas_last_reg = None
            continue
        svc = NAS_SVC_RE.search(line)
        if svc:
            _push_nas(svc.group(1), "Service Request", ts=ts, log=_log_excerpt(raw))
            continue
        if "Send Service Reject with cause" in line and _nas_proc_imsi:
            _push_nas(_nas_proc_imsi, "Service Reject", ts=ts, log=_log_excerpt(raw))
            continue
        pdu = NAS_PDU_REQ_RE.search(line)
        if pdu:
            detail = f"PDU Session ID {pdu.group(2)}" if pdu.group(2) else ""
            _push_nas(
                pdu.group(1),
                "PDU Session Establishment Request",
                detail=detail,
                ts=ts,
                log=_log_excerpt(raw),
            )
            continue
        if "Handling UE-initiated De-registration Request" in line:
            _nas_dereg_pending = True
            _nas_dereg_accept = False
            _nas_dereg_ts = ts
            _nas_dereg_log = _log_excerpt(raw)
            continue
        if "De-registration Accept message buffer" in line and _nas_dereg_pending:
            _nas_dereg_accept = True
            continue
        deleted = NAS_DEL_RE.search(line)
        if deleted and _nas_dereg_pending:
            _push_nas(
                deleted.group(1),
                "Deregistration Request",
                detail=(
                    ""
                    if _nas_dereg_accept
                    else "switch-off，AMF 未发送 Deregistration Accept"
                ),
                ts=_nas_dereg_ts or ts,
                log=_nas_dereg_log or _log_excerpt(raw),
            )
            if _nas_dereg_accept:
                _push_nas(
                    deleted.group(1),
                    "Deregistration Accept",
                    ts=ts,
                    log=_log_excerpt(raw),
                )
            _nas_dereg_pending = False
            _nas_dereg_accept = False
            _nas_dereg_ts = ""
            _nas_dereg_log = ""
            continue
        rel = AMF_REL_RE.search(line)
        if rel:
            pair = (int(rel.group(1)), int(rel.group(2)))
            imsi = owners.get(pair) or _ngap_owner.get(pair)
            if imsi:
                _push_nas(
                    imsi,
                    "UE Context Release",
                    detail=(
                        f"RAN UE NGAP ID {rel.group(1)} · "
                        f"AMF UE NGAP ID {rel.group(2)}"
                    ),
                    ts=ts,
                    log=_log_excerpt(raw),
                )


def _pdu_accept_is_reprint(imsi: str, detail: str, ts: str) -> bool:
    """SMF reprints the session dump. Compare event times, not insertion order.

    History replay stores every AMF request before the SMF dumps. A later
    dump is a new Accept when a request or a release is newer than the last
    Accept, even if the IPv4 address did not change.
    """
    last_accept: dict[str, str] | None = None
    last_request_t = ""
    last_release_t = ""
    for ev in _nas.get(imsi) or []:
        name = ev["name"]
        when = ev.get("t") or ""
        if name == "PDU Session Establishment Accept":
            last_accept = ev
        elif name == "PDU Session Establishment Request" and when >= last_request_t:
            last_request_t = when
        elif name == "PDU Session Release" and when >= last_release_t:
            last_release_t = when
    if last_accept is None or last_accept.get("detail") != detail:
        return False
    accept_t = last_accept.get("t") or ""
    if last_release_t and last_release_t >= accept_t:
        return False
    if last_request_t and (
        last_request_t > accept_t or (last_request_t == accept_t and ts > accept_t)
    ):
        return False
    return True


def apply_smf_sessions(
    log_text: str,
    sessions: dict[str, dict[str, Any]],
    ctx_owner: dict[int, str],
) -> None:
    """Fold one SMF log slice into PDU session state.

    ACTIVE comes from the session dump (SUPI / PDU Session ID / PAA IPv4),
    bound to the decimal smf_ref (same value as 'SMF Context ID').
    'method modify' is an N4 update (including AN release while the session
    stays anchored) and does not change PDU state. 'method release' plus
    'accepted by UPFs' marks that context RELEASED.
    """
    pending_ctx: int | None = None
    pending_imsi: str | None = None
    pending_pdu: str | None = None
    awaiting_release: str | None = None
    release_ref: int | None = None
    for line in log_text.splitlines():
        ctx = SMF_CTX_RE.search(line)
        if ctx:
            pending_ctx = int(ctx.group(1), 16)
            pending_imsi = None
            pending_pdu = None
            continue
        supi = SMF_SUPI_LINE_RE.search(line)
        if supi:
            pending_imsi = supi.group(1)
            continue
        pdu = SMF_PDU_ID_RE.search(line)
        if pdu and pending_imsi:
            pending_pdu = pdu.group(1)
            continue
        paa = SMF_PAA_RE.search(line)
        if paa and pending_imsi:
            sessions[pending_imsi] = {
                "pdu_id": int(pending_pdu) if pending_pdu else None,
                "pdu_ip": paa.group(1),
                "pdu_state": "ACTIVE",
                "ctx": pending_ctx,
            }
            if pending_ctx is not None:
                ctx_owner[pending_ctx] = pending_imsi
            # SMF reprints the session dump on every poll. A second Accept
            # with the same address is the same session, not a new NAS message.
            detail = f"UE IPv4 {paa.group(1)}"
            if not _pdu_accept_is_reprint(pending_imsi, detail, _line_clock(line)):
                _push_nas(
                    pending_imsi,
                    "PDU Session Establishment Accept",
                    detail=detail,
                    ts=_line_clock(line),
                    log=_log_excerpt(line),
                )
            continue
        ref = SMF_REF_RE.search(line)
        if ref and ref.group(2) == "release":
            release_ref = int(ref.group(1))
            awaiting_release = ctx_owner.get(release_ref)
            continue
        found = SMF_RETRIEVE_RE.search(line)
        if found and release_ref is not None:
            awaiting_release = found.group(1)
            ctx_owner[release_ref] = awaiting_release
            continue
        if SMF_RELEASED_MARK in line and awaiting_release:
            sess = sessions.get(awaiting_release)
            if sess is not None:
                sess["pdu_state"] = "RELEASED"
                sess["pdu_ip"] = None
            prev = None
            for ev in reversed(_nas.get(awaiting_release) or []):
                if ev["name"] in (
                    "PDU Session Establishment Accept",
                    "PDU Session Release",
                ):
                    prev = ev
                    break
            if not (prev and prev["name"] == "PDU Session Release"):
                _push_nas(
                    awaiting_release,
                    "PDU Session Release",
                    detail="SMF 会话已释放",
                    ts=_line_clock(line),
                    log=_log_excerpt(line),
                )
            awaiting_release = None
            release_ref = None


def registered_mm(mm: str | None) -> bool:
    text = mm or ""
    return "REGISTERED" in text and "DEREGISTERED" not in text


def resolve_mm_state(imsi: str, live: dict[str, str]) -> str:
    """Prefer live AMF row; else hold last known state briefly.

    During deregistered → registered the UE often drops out of one AMF table
    dump; showing UNKNOWN for that poll is noisy. Sticky only applies when we
    previously observed a real 5GMM-* state for this IMSI.
    """
    now = time.monotonic()
    state = (live.get("mm_state") or "").strip()
    with _mm_sticky_lock:
        if state:
            _mm_sticky[imsi] = (state, now)
            return state
        prev = _mm_sticky.get(imsi)
        if prev and (now - prev[1]) <= MM_STICKY_SEC:
            return prev[0]
    return "UNKNOWN"


def docker_logs(container: str, since: str, tail: str | None, timeout: float) -> str:
    cmd = ["docker", "logs", "--timestamps", container, "--since", since]
    if tail:
        cmd.extend(["--tail", tail])
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0 and not text.strip():
        raise RuntimeError(f"docker logs {container} failed rc={proc.returncode}")
    return text


def fetch_amf_status() -> dict[str, dict[str, str]]:
    try:
        text = docker_logs(AMF_CONTAINER, "5m", "4000", 8)
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        return {"__error__": {"mm_state": f"amf_log_error: {exc}"}}
    with _access_lock:
        apply_amf_access_log(text, _cm, _ngap_owner)
        apply_nas_trace(text)
    return parse_amf_ue_table(text)


def parse_smf_pdu_ips(log_text: str) -> dict[str, str]:
    """Map IMSI -> last ACTIVE PDU IPv4 from one SMF log slice.

    SMF prints the allocated address (PAA IPv4), which is what lands on
    oaitun — not the UDR staticIpAddress seed.
    """
    sessions: dict[str, dict[str, Any]] = {}
    apply_smf_sessions(log_text, sessions, {})
    return {
        imsi: sess["pdu_ip"]
        for imsi, sess in sessions.items()
        if sess.get("pdu_state") == "ACTIVE" and sess.get("pdu_ip")
    }


def _smf_read_args() -> tuple[str, float]:
    """(docker --since, timeout). First read replays history; later reads follow."""
    if _smf_cursor is None:
        return SMF_HISTORY_SINCE, 25
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max(0, _smf_cursor - 30)))
    return since, 15


def fetch_smf_sessions() -> None:
    global _smf_cursor
    since, timeout = _smf_read_args()
    try:
        text = docker_logs(SMF_CONTAINER, since, None, timeout)
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        return
    with _access_lock:
        apply_smf_sessions(text, _pdu, _ctx_owner)
    _smf_cursor = time.time()


def prime_access_history() -> None:
    """Replay a few hours of AMF/SMF once per process.

    The 5-minute AMF window is enough to refresh, and too short to notice a
    context release that already happened. The replay runs before the short
    window so a newer event in the short window still wins.
    """
    global _history_primed, _smf_cursor
    with _prime_lock:
        if _history_primed:
            return
        try:
            amf_text = docker_logs(AMF_CONTAINER, AMF_HISTORY_SINCE, None, 25)
        except (OSError, subprocess.TimeoutExpired, RuntimeError):
            amf_text = ""
        try:
            smf_text = docker_logs(SMF_CONTAINER, SMF_HISTORY_SINCE, None, 25)
        except (OSError, subprocess.TimeoutExpired, RuntimeError):
            smf_text = ""
        with _access_lock:
            if amf_text:
                apply_amf_access_log(amf_text, _cm, _ngap_owner)
                apply_nas_trace(amf_text)
            if smf_text:
                apply_smf_sessions(smf_text, _pdu, _ctx_owner)
                _smf_cursor = time.time()
            _history_primed = True


def access_for(imsi: str, mm: str) -> dict[str, Any]:
    with _access_lock:
        registered = registered_mm(mm)
        cm = _cm.get(imsi) if registered else None
        sess = _pdu.get(imsi)
        # AMF has already moved the UE to DEREGISTERED. A PDU row left over
        # from the last session dump is not an active session.
        if sess is not None and sess.get("pdu_state") == "ACTIVE" and not registered:
            sess["pdu_state"] = "RELEASED"
            sess["pdu_ip"] = None
        view = dict(sess or {})
        nas = [dict(ev) for ev in (_nas.get(imsi) or [])]
        nas.sort(key=lambda ev: ev.get("t") or "")
    state = view.get("pdu_state")
    return {
        "cm_state": cm,
        "pdu_state": state,
        "pdu_id": view.get("pdu_id"),
        "pdu_ip": view.get("pdu_ip") if state == "ACTIVE" else None,
        "nas": nas,
    }


def _query_ut_hosts() -> dict[str, dict[str, Any]]:
    from pymongo import MongoClient

    client = MongoClient(SINE_MONGO_URI, serverSelectionTimeoutMS=1500, connectTimeoutMS=1500)
    try:
        out: dict[str, dict[str, Any]] = {}
        docs = client["sine"]["UtRegistry"].find(
            {"status": "attached"},
            {"_id": 0, "ut_id": 1, "name": 1, "container_id": 1, "host_ip": 1, "remote": 1},
        )
        for d in docs:
            hp = (d.get("host_ip") or "").strip()
            # Local attach stores no host_ip: the UT runs on the master itself.
            info = {
                "host_ip": hp if (d.get("remote") or hp) else SINE_MASTER_IP,
                "container": d.get("container_id"),
            }
            for key in (d.get("ut_id"), d.get("name")):
                if key:
                    out[str(key)] = info
        return out
    finally:
        client.close()


def fetch_ut_hosts() -> tuple[dict[str, dict[str, Any]], str | None]:
    """Attached UT name → {host_ip, container} from SINE UtRegistry, cached briefly."""
    global _ut_host_cache
    with _ut_host_lock:
        at, hosts, err = _ut_host_cache
        if time.monotonic() - at < UT_HOST_TTL_SEC:
            return hosts, err
        try:
            hosts, err = _query_ut_hosts(), None
        except ImportError:
            hosts, err = {}, "pymongo not installed"
        except Exception as exc:
            hosts, err = {}, f"UtRegistry: {exc}"
        _ut_host_cache = (time.monotonic(), hosts, err)
        return hosts, err


def merge_ues() -> dict[str, Any]:
    lab = load_lab()
    subs = list_subscriptions()
    prime_access_history()
    amf = fetch_amf_status()
    fetch_smf_sessions()
    ut_hosts, ut_host_error = fetch_ut_hosts()
    amf_error = None
    if "__error__" in amf:
        amf_error = amf.pop("__error__")["mm_state"]

    ues = []
    for s in subs:
        live = amf.get(s["imsi"]) or {}
        mm = resolve_mm_state(s["imsi"], live)
        access = access_for(s["imsi"], mm)
        row = enrich_ue_row(
            s["imsi"],
            {
                **s,
                "mm_state": mm,
                "guti": live.get("guti"),
                "cell_id": live.get("cell_id"),
                "ran_ue_ngap_id": live.get("ran_ue_ngap_id"),
                "amf_ue_ngap_id": live.get("amf_ue_ngap_id"),
                # PDU address only while the session is ACTIVE. static_ip is the UDR seed.
                "cm_state": access["cm_state"],
                "pdu_state": access["pdu_state"],
                "pdu_id": access["pdu_id"],
                "pdu_ip": access["pdu_ip"],
            },
            lab,
        )
        ut = ut_hosts.get(str(row.get("name") or "")) or {}
        inv = (lab.get("inventory") or {}).get(s["imsi"]) or {}
        row["host_ip"] = ut.get("host_ip") or inv.get("host_ip")
        row["ut_container"] = ut.get("container")
        ues.append(row)
    names = {str(row.get("imsi")): str(row.get("name") or row.get("imsi")) for row in ues}
    return {
        "ues": ues,
        "nas": nas_timeline(lab, names),
        "amf_error": amf_error,
        "ut_host_error": ut_host_error,
    }


def _load_nas_clear() -> None:
    """Read the clear watermark once. Caller of _push_nas holds _access_lock."""
    global _nas_cleared_at, _nas_clear_loaded
    if _nas_clear_loaded:
        return
    _nas_clear_loaded = True
    try:
        data = json.loads(NAS_CLEAR_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        _nas_cleared_at = ""
        return
    _nas_cleared_at = str(data.get("cleared_at") or "")


def clear_nas() -> dict[str, Any]:
    """Drop the stored NAS list and remember the clear time.

    Later log folds skip lines at or before this UTC second, so the page
    poll does not put the cleared messages back.
    """
    global _nas_cleared_at, _nas_clear_loaded
    cleared_at = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    with _access_lock:
        _nas.clear()
        _nas_cleared_at = cleared_at
        _nas_clear_loaded = True
    NAS_CLEAR_PATH.write_text(
        json.dumps({"cleared_at": cleared_at}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {"ok": True, "cleared_at": cleared_at}


def nas_csv(rows: list[dict[str, str]]) -> bytes:
    """CSV of the NAS list, oldest first, with a UTF-8 BOM for Excel."""
    import csv
    import io

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["时间", "UE", "IMSI", "源", "目的", "层", "消息", "内容", "路径"])
    for row in rows:
        writer.writerow(
            [
                row.get("t") or "",
                row.get("ue") or "",
                row.get("imsi") or "",
                row.get("src") or "",
                row.get("dst") or "",
                row.get("layer") or "",
                row.get("name") or "",
                row.get("content") or "",
                row.get("path") or "",
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def nas_export_rows() -> list[dict[str, str]]:
    """Current NAS rows, after the same history fold the status page uses."""
    data = merge_ues()
    rows = data.get("nas") or []
    return [dict(row) for row in rows]


def nas_timeline(lab: dict[str, Any], names: dict[str, str]) -> list[dict[str, str]]:
    """All stored NAS rows, oldest first, with UE and gNB names filled in."""
    gnbs = lab.get("gnbs") or []
    gnb = str((gnbs[0] or {}).get("name") or "gNB") if gnbs else "gNB"
    rows: list[dict[str, str]] = []
    with _access_lock:
        stored = [
            (imsi, dict(ev))
            for imsi, events in _nas.items()
            for ev in events
        ]
    for imsi, ev in stored:
        ue = names.get(imsi) or imsi

        def label(role: str) -> str:
            if role == "UE":
                return ue
            if role == "gNB":
                return gnb
            return role

        rows.append(
            {
                "t": ev.get("t") or "",
                "imsi": imsi,
                "ue": ue,
                "src": label(ev.get("src") or ""),
                "dst": label(ev.get("dst") or ""),
                "layer": ev.get("layer") or "",
                "name": ev.get("name") or "",
                "content": ev.get("content") or ev.get("detail") or ev.get("name") or "",
                "path": ev.get("path") or "",
                "log": ev.get("log") or "",
            }
        )
    rows.sort(key=lambda row: row.get("t") or "")
    return rows[-400:]


class OpBusy(RuntimeError):
    """Another reset or force-off is still running."""


class OpFailed(RuntimeError):
    """docker or ssh finished with an error."""


_DOCKER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_UE_CONTAINER_RE = re.compile(r"^sine-user-[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:_-]{0,253}$")
_SSH_USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_SESSION_TARGETS = frozenset({"sessions", "session", "clear", "pdu", "residual"})

_NF_READY_FMT = (
    "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}\t{{.State.Status}}"
)


def _nf_name(key: str) -> str:
    return {"amf": AMF_CONTAINER, "smf": SMF_CONTAINER, "upf": UPF_CONTAINER}[key]


def reset_plan(target: str) -> list[str]:
    """Containers to restart, in order.

    Residual-session clear restarts UPF then SMF so PFCP reassociates and
    stale SEIDs disappear. AMF stays up so NGAP to the gNB is not dropped.
    """
    key = str(target or "").strip().lower()
    if key in _SESSION_TARGETS:
        names = [_nf_name("upf"), _nf_name("smf")]
    elif key in ("upf", "smf", "amf"):
        names = [_nf_name(key)]
    else:
        raise ValueError("target must be sessions, upf, smf, or amf")
    for name in names:
        if not _DOCKER_NAME_RE.fullmatch(name or ""):
            raise ValueError(f"unexpected container {name!r}")
    return names


def container_ready_line(line: str) -> bool:
    """True when `docker inspect` reports healthy, or running with no healthcheck."""
    text = (line or "").strip()
    if "\t" not in text:
        return False
    health, state = text.split("\t", 1)
    if state.strip().lower() != "running":
        return False
    return health.strip().lower() in ("healthy", "none", "")


def canonical_ue_container(raw: str, name: str) -> str:
    """UtRegistry stores the container hostname (`sine-user-<ut>`)."""
    candidate = (raw or "").strip()
    if _UE_CONTAINER_RE.fullmatch(candidate):
        return candidate
    fallback = f"sine-user-{name}" if name else ""
    if _UE_CONTAINER_RE.fullmatch(fallback):
        return fallback
    raise ValueError(f"unexpected UE container {candidate or name!r}")


def ue_force_off_script(container: str) -> str:
    """Stop the in-container watchdog, then kill and remove the UT container.

    `docker update --restart=no` runs before the kill so `--restart on-failure`
    does not bring the container back. Failures of the first three steps are
    ignored so a wedged container still reaches `docker rm -f`.
    """
    if not _UE_CONTAINER_RE.fullmatch(container or ""):
        raise ValueError(f"unexpected UE container {container!r}")
    name = shlex.quote(container)
    return (
        f"docker exec {name} sh -c 'touch /tmp/sine-ue-watch.stop' >/dev/null 2>&1 || true; "
        f"docker update --restart=no {name} >/dev/null 2>&1 || true; "
        f"docker kill --signal=KILL {name} >/dev/null 2>&1 || true; "
        f"docker rm -f {name}"
    )


def ue_force_off_argv(host: str, container: str, *, local_ips: set[str]) -> list[str]:
    """Local `sh -c` when the UE is on this host, otherwise `ssh ut@host`."""
    script = ue_force_off_script(container)
    dest = (host or "").strip()
    if not dest or dest in local_ips or dest in ("localhost", "127.0.0.1"):
        return ["sh", "-c", script]
    if not _HOST_RE.fullmatch(dest):
        raise ValueError(f"unexpected host {dest!r}")
    user = UT_SSH_USER
    if not _SSH_USER_RE.fullmatch(user or ""):
        raise ValueError("unexpected UT_SSH_USER")
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=8",
        "-o",
        "StrictHostKeyChecking=accept-new",
        f"{user}@{dest}",
        script,
    ]


def resolve_attached_ue(imsi: str) -> tuple[str, str, str]:
    """Return (host_ip, container, name) for an attached UT. Never trust the client name."""
    imsi = str(imsi or "").strip()
    if not re.fullmatch(r"\d{15}", imsi):
        raise ValueError("imsi must be 15 digits")
    lab = load_lab()
    inv = (lab.get("inventory") or {}).get(imsi) or {}
    name = str(inv.get("name") or "")
    hosts, err = fetch_ut_hosts()
    info = hosts.get(name) if name else None
    if not info:
        hint = f" ({err})" if err else ""
        raise ValueError(f"{name or imsi} is not attached{hint}")
    container = canonical_ue_container(str(info.get("container") or ""), name)
    host = str(info.get("host_ip") or inv.get("host_ip") or "")
    return host, container, name or imsi


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise OpFailed(f"timed out running {argv[0]}") from exc


def _acquire_op() -> None:
    if not _cn_op_lock.acquire(blocking=False):
        raise OpBusy("another core or UE operation is already running")


def wait_nf_ready(name: str, timeout_s: float | None = None) -> str:
    """Poll docker until the container is healthy, or running without a healthcheck."""
    limit = NF_READY_TIMEOUT_SEC if timeout_s is None else timeout_s
    deadline = time.monotonic() + limit
    last = "missing"
    while True:
        proc = _run(
            ["docker", "inspect", "-f", _NF_READY_FMT, name],
            8,
        )
        last = (proc.stdout or "").strip() or (proc.stderr or "").strip() or "missing"
        if proc.returncode == 0 and container_ready_line(last):
            return last
        if time.monotonic() >= deadline:
            return last
        time.sleep(2)


def reset_core(target: str) -> dict[str, Any]:
    names = reset_plan(target)
    key = str(target or "").strip().lower()
    action = "sessions" if key in _SESSION_TARGETS else key
    _acquire_op()
    try:
        steps: list[dict[str, str]] = []
        for name in names:
            proc = _run(["docker", "restart", name], 90)
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()
                raise OpFailed(detail or f"docker restart {name} failed")
            ready = wait_nf_ready(name)
            steps.append({"container": name, "ready": ready})
            if not container_ready_line(ready):
                raise OpFailed(f"{name} is not ready after restart ({ready})")
        return {"ok": True, "target": action, "steps": steps}
    finally:
        _cn_op_lock.release()


def force_off_ue(imsi: str) -> dict[str, Any]:
    host, container, name = resolve_attached_ue(imsi)
    _host_name, local_ip = _local_host_identity()
    argv = ue_force_off_argv(host, container, local_ips={local_ip, "localhost", "127.0.0.1"})
    _acquire_op()
    try:
        proc = _run(argv, 45)
    finally:
        _cn_op_lock.release()
    detail = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        raise OpFailed(err or detail or f"force off {name} failed")
    return {
        "ok": True,
        "imsi": imsi,
        "name": name,
        "host": host,
        "container": container,
        "detail": detail,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "oai-cn5g-web/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any) -> None:
        raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(code, raw, "application/json; charset=utf-8")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                html = (STATIC / "index.html").read_bytes()
                self._send(200, html, "text/html; charset=utf-8")
                return
            if path == "/api/ues":
                self._json(200, merge_ues())
                return
            if path == "/api/nas/export":
                stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
                body = nas_csv(nas_export_rows())
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="nas-{stamp}.csv"',
                )
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/lab":
                lab = load_lab()
                self._json(
                    200,
                    {
                        "identity": lab.get("identity"),
                        "ran": lab.get("ran"),
                        "cn": lab.get("cn"),
                        "gnbs": enrich_gnbs(lab),
                        "containers": fetch_cn_containers(lab),
                    },
                )
                return
            if path == "/api/health":
                lab = load_lab()
                containers = fetch_cn_containers(lab)
                self._json(
                    200,
                    {
                        "ok": all(c.get("ok") for c in containers) if containers else True,
                        "mysql": f"{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}",
                        "amf": AMF_CONTAINER,
                        "port": PORT,
                        "lab_json": str(LAB_PATH),
                        "containers": containers,
                    },
                )
                return
            self._json(404, {"error": "not found"})
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path == "/api/cn/reset":
                body = self._read_json()
                self._json(200, reset_core(str(body.get("target") or "")))
                return
            if path == "/api/nas/clear":
                self._json(200, clear_nas())
                return
            poweroff = re.fullmatch(r"/api/ues/(\d{15})/poweroff", path)
            if poweroff:
                self._json(200, force_off_ue(poweroff.group(1)))
                return
            if path != "/api/ues":
                self._json(404, {"error": "not found"})
                return
            body = self._read_json()
            imsi = body.get("imsi")
            if imsi is not None and imsi != "":
                imsi = str(imsi)
            else:
                imsi = None
            created = add_ue(imsi)
            self._json(201, created)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
        except OpBusy as exc:
            self._json(409, {"error": str(exc)})
        except OpFailed as exc:
            self._json(502, {"error": str(exc)})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"error": str(exc)})

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            prefix = "/api/ues/"
            if not path.startswith(prefix):
                self._json(404, {"error": "not found"})
                return
            imsi = path[len(prefix) :].strip("/")
            delete_ue(imsi)
            self._json(200, {"deleted": imsi})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"error": str(exc)})


def main() -> None:
    httpd = ThreadingHTTPServer((LISTEN_HOST, PORT), Handler)
    print(
        f"oai-cn5g-web listening on http://{LISTEN_HOST}:{PORT}/ "
        f"(mysql={MYSQL_HOST} amf={AMF_CONTAINER})",
        flush=True,
    )
    httpd.serve_forever()


if __name__ == "__main__":
    main()
