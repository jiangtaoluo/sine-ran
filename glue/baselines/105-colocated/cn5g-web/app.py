#!/usr/bin/env python3
"""oai-cn5g lab Web UI: show CN / gNB / UE status (AMF 5GMM); API still supports subscribe."""

from __future__ import annotations

import json
import os
import re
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

MYSQL_HOST = os.environ.get("MYSQL_HOST", "192.168.70.131")
MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))
MYSQL_USER = os.environ.get("MYSQL_USER", "test")
MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "test")
MYSQL_DB = os.environ.get("MYSQL_DB", "oai_db")
AMF_CONTAINER = os.environ.get("AMF_CONTAINER", "oai-amf")
SMF_CONTAINER = os.environ.get("SMF_CONTAINER", "oai-smf")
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
                    "lon": 106.484296,
                    "lat": 29.608574,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000102": {
                    "name": "5gCQ02",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.50687,
                    "lat": 29.612038,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000103": {
                    "name": "5gCQ03",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.53137,
                    "lat": 29.595695,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000104": {
                    "name": "5gCQ04",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.538152,
                    "lat": 29.561805,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000105": {
                    "name": "5gCQ05",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.513614,
                    "lat": 29.525348,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000106": {
                    "name": "5gCQ06",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.475704,
                    "lat": 29.573426,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000107": {
                    "name": "5gCQ07",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.45313,
                    "lat": 29.569962,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000108": {
                    "name": "5gCQ08",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.42863,
                    "lat": 29.586305,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000109": {
                    "name": "5gCQ09",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.421848,
                    "lat": 29.620195,
                    "alt_m": 10.05,
                    "has_trajectory": False
            },
            "001010000000110": {
                    "name": "5gCQ10",
                    "ue_gw": "gsCQ",
                    "ue_gnb": "10.51.1.254",
                    "lon": 106.446386,
                    "lat": 29.656652,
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
SMF_SUPI_RE = re.compile(r"imsi-(\d{15})")
# Session allocation only — do not match SMF pool banner "PAA Ipv4: 10.0.1.2".
SMF_PAA_RE = re.compile(
    r"(?:PAA,\s*Ipv4 Address:|UE IPv4 Address)\s*(\d+\.\d+\.\d+\.\d+)",
    re.IGNORECASE,
)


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


def fetch_amf_status() -> dict[str, dict[str, str]]:
    try:
        proc = subprocess.run(
            [
                "docker",
                "logs",
                AMF_CONTAINER,
                "--tail",
                "4000",
                "--since",
                "5m",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"__error__": {"mm_state": f"amf_log_error: {exc}"}}

    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0 and not text.strip():
        return {
            "__error__": {
                "mm_state": f"docker logs failed rc={proc.returncode}",
            }
        }
    return parse_amf_ue_table(text)


def parse_smf_pdu_ips(log_text: str) -> dict[str, str]:
    """Map IMSI -> last observed PDU IPv4 from oai-smf logs.

    SMF prints the allocated address (PAA), which is what lands on oaitun —
    not the UDR staticIpAddress seed the Web UI used to show.
    """
    ips: dict[str, str] = {}
    last_imsi: str | None = None
    for line in log_text.splitlines():
        sm = SMF_SUPI_RE.search(line)
        if sm:
            last_imsi = sm.group(1)
        pm = SMF_PAA_RE.search(line)
        if pm and last_imsi:
            ips[last_imsi] = pm.group(1)
    return ips


def fetch_smf_pdu_ips() -> dict[str, str]:
    try:
        proc = subprocess.run(
            [
                "docker",
                "logs",
                SMF_CONTAINER,
                "--tail",
                "8000",
                "--since",
                "30m",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0 and not text.strip():
        return {}
    return parse_smf_pdu_ips(text)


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
    amf = fetch_amf_status()
    smf_ips = fetch_smf_pdu_ips()
    ut_hosts, ut_host_error = fetch_ut_hosts()
    amf_error = None
    if "__error__" in amf:
        amf_error = amf.pop("__error__")["mm_state"]

    ues = []
    for s in subs:
        live = amf.get(s["imsi"]) or {}
        mm = resolve_mm_state(s["imsi"], live)
        # PDU IP only while AMF still has the UE registered; SMF logs linger.
        pdu = smf_ips.get(s["imsi"]) if mm == "5GMM-REGISTERED" else None
        row = enrich_ue_row(
            s["imsi"],
            {
                **s,
                "mm_state": mm,
                "guti": live.get("guti"),
                "cell_id": live.get("cell_id"),
                "ran_ue_ngap_id": live.get("ran_ue_ngap_id"),
                "amf_ue_ngap_id": live.get("amf_ue_ngap_id"),
                # Live PDU address from SMF; static_ip remains the UDR seed.
                "pdu_ip": pdu,
            },
            lab,
        )
        ut = ut_hosts.get(str(row.get("name") or "")) or {}
        inv = (lab.get("inventory") or {}).get(s["imsi"]) or {}
        row["host_ip"] = ut.get("host_ip") or inv.get("host_ip")
        row["ut_container"] = ut.get("container")
        ues.append(row)
    return {
        "ues": ues,
        "amf_error": amf_error,
        "ut_host_error": ut_host_error,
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
