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
LISTEN_HOST = os.environ.get("LISTEN_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "9999"))
# Hold last known 5GMM across brief AMF-table gaps (dereg → re-reg).
MM_STICKY_SEC = float(os.environ.get("MM_STICKY_SEC", "60"))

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


def synthesize_gnbs(lab: dict[str, Any]) -> list[dict[str, Any]]:
    """One gNB row from identity + ran + cn when lab.json has no gnbs[]."""
    ident = lab.get("identity") or {}
    ran = lab.get("ran") or {}
    cn = lab.get("cn") or {}
    return [
        {
            "name": "gnb-rfsim",
            "ue_gw": ident.get("ue_gw") or "gsCQ",
            "rfsim": ident.get("ue_gnb") or "10.51.1.254",
            "rfsim_port": 4043,
            "gnb_ng": cn.get("gnb_ng") or "192.168.70.190",
            "band": ran.get("band", 78),
            "dl_freq_mhz": ran.get("dl_freq_mhz", 3319.68),
            "prb": ran.get("prb", 24),
            "numerology": ran.get("numerology", 1),
            "channel_model": ran.get("channel_model") or "AWGN",
            "ploss_db": ran.get("ploss_db", 20),
        }
    ]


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


def merge_ues() -> dict[str, Any]:
    lab = load_lab()
    subs = list_subscriptions()
    amf = fetch_amf_status()
    smf_ips = fetch_smf_pdu_ips()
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
        ues.append(row)
    return {
        "ues": ues,
        "amf_error": amf_error,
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
                        "gnbs": lab.get("gnbs") or [],
                    },
                )
                return
            if path == "/api/health":
                self._json(
                    200,
                    {
                        "ok": True,
                        "mysql": f"{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}",
                        "amf": AMF_CONTAINER,
                        "port": PORT,
                        "lab_json": str(LAB_PATH),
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
