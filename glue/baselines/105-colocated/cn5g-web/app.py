#!/usr/bin/env python3
"""oai-cn5g lab Web UI: add UE subscriptions and show AMF 5GMM state."""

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
SMF_PAA_RE = re.compile(
    r"(?:PAA,\s*Ipv4 Address:|UE IPv4 Address|PAA IPv4:)\s*(\d+\.\d+\.\d+\.\d+)",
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
        out.append(
            {
                "imsi": ueid,
                "supi": row.get("supi") or ueid,
                "auth_method": row.get("authenticationMethod"),
                "algorithm": row.get("algorithmId"),
                "plmn": sm.get("servingPlmnid"),
                "snssai": sm.get("singleNssai"),
                "static_ip": parse_static_ip(sm.get("dnnConfigurations")),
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
    subs = list_subscriptions()
    amf = fetch_amf_status()
    smf_ips = fetch_smf_pdu_ips()
    amf_error = None
    if "__error__" in amf:
        amf_error = amf.pop("__error__")["mm_state"]

    ues = []
    for s in subs:
        live = amf.get(s["imsi"]) or {}
        ues.append(
            {
                **s,
                "mm_state": resolve_mm_state(s["imsi"], live),
                "guti": live.get("guti"),
                "cell_id": live.get("cell_id"),
                "ran_ue_ngap_id": live.get("ran_ue_ngap_id"),
                "amf_ue_ngap_id": live.get("amf_ue_ngap_id"),
                # Live PDU address from SMF; static_ip remains the UDR seed.
                "pdu_ip": smf_ips.get(s["imsi"]),
            }
        )
    return {"ues": ues, "amf_error": amf_error}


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
            if path == "/api/health":
                self._json(
                    200,
                    {
                        "ok": True,
                        "mysql": f"{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}",
                        "amf": AMF_CONTAINER,
                        "port": PORT,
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
