"""CM / PDU parsers for the oai-cn5g sidecar. No docker, no MySQL."""

import sys
import types
import unittest

# app.py imports pymysql at load; the parsers themselves do not use it.
if "pymysql" not in sys.modules:
    pymysql = types.ModuleType("pymysql")
    pymysql.cursors = types.SimpleNamespace(DictCursor=object)
    sys.modules["pymysql"] = pymysql

import app  # noqa: E402


IMSI = "001010000000001"
TABLE = """
|  Index |     5GMM State     |                IMSI/SUPI               |        GUTI        |   RAN UE NGAP ID   |   AMF UE NGAP ID   |        PLMN        |       Cell Id      |
|    1   |   5GMM-REGISTERED  |             001010000000001            |00101010041302146716|        0x01        |        0x0F        |       001,01       |      0000e014e     |
|    2   |  5GMM-DEREGISTERED |             001010000000101            |00101010041235441820|        0x02        |        0x0E        |       001,01       |      0000e014e     |
------------------------------------------------------------------------------------------------
"""
ASSOC = "[amf_n1] [info] Associating SUPI (imsi-001010000000001) with NAS context"
UC_UPDATE = "[amf_n1] [debug] Update UC context, SUPI imsi-001010000000001"
CONN_STATUS = (
    "[amf_n1] [debug] Signal the UE Connectivity Status Event notification "
    "for SUPI imsi-001010000000001"
)
PDU_ESTAB = (
    "[amf_sbi] [debug] Handle PDU Session Establishment Request "
    "(SUPI imsi-001010000000001, PDU Session ID 1)"
)
REL = "[amf_n2] [debug] UE Context Release Complete ran_ue_ngap_id (1) amf_ue_ngap_id (15)"

SMF_UP = """
[smf_app] [debug] Generated a SMF Context ID 0xf
[smf_app] [info] Set PDU Session Status to PDU Session Status Active
SUPI:\t\t\t\timsi-001010000000001
\tPDU Session ID:\t\t\t1
\tPAA IPv4:\t\t10.0.0.6
[smf_api] [info] smf_ref 15, method modify
"""
SMF_REL = """
[smf_api] [info] smf_ref 15, method release
[smf_app] [info] PDU Session Release SM Context accepted by UPFs
"""


class AccessParseTest(unittest.TestCase):
    def test_ran_id_alone_is_not_cm_connected(self):
        cm: dict[str, str] = {}
        owner: dict[tuple[int, int], str] = {}
        app.apply_amf_access_log(TABLE, cm, owner)
        self.assertEqual(cm, {})
        self.assertEqual(owner[(1, 15)], IMSI)
        # Stale NGAP ids on a deregistered row do not invent a connection.
        self.assertEqual(owner[(2, 14)], "001010000000101")

    def test_associate_then_release_then_associate(self):
        cm: dict[str, str] = {}
        owner: dict[tuple[int, int], str] = {}
        app.apply_amf_access_log(TABLE + ASSOC + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-CONNECTED")
        app.apply_amf_access_log(REL + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-IDLE")
        app.apply_amf_access_log(ASSOC + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-CONNECTED")

    def test_release_then_uc_update_marks_connected_without_associate(self):
        """Re-registration after AN release often skips Associating SUPI."""
        cm: dict[str, str] = {}
        owner: dict[tuple[int, int], str] = {}
        app.apply_amf_access_log(TABLE + "\n" + REL + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-IDLE")
        app.apply_amf_access_log(UC_UPDATE + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-CONNECTED")
        app.apply_amf_access_log(REL + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-IDLE")
        app.apply_amf_access_log(CONN_STATUS + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-CONNECTED")
        app.apply_amf_access_log(REL + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-IDLE")
        app.apply_amf_access_log(PDU_ESTAB + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-CONNECTED")

    def test_release_uses_decimal_against_hex_table(self):
        cm: dict[str, str] = {}
        owner: dict[tuple[int, int], str] = {}
        app.apply_amf_access_log(TABLE + "\n" + REL + "\n", cm, owner)
        self.assertEqual(cm[IMSI], "CM-IDLE")
        # The other UE's ids were not released.
        self.assertNotIn("001010000000101", cm)

    def test_pdu_stays_active_on_n4_modify_and_clears_on_release(self):
        sessions: dict = {}
        ctx: dict[int, str] = {}
        app.apply_smf_sessions(SMF_UP, sessions, ctx)
        self.assertEqual(sessions[IMSI]["pdu_state"], "ACTIVE")
        self.assertEqual(sessions[IMSI]["pdu_ip"], "10.0.0.6")
        self.assertEqual(app._nas[IMSI][-1]["src"], "SMF")
        self.assertEqual(app._nas[IMSI][-1]["dst"], "UE")
        self.assertIn("10.0.0.6", app._nas[IMSI][-1]["content"])
        self.assertEqual(sessions[IMSI]["pdu_id"], 1)
        self.assertEqual(ctx[15], IMSI)
        app.apply_smf_sessions(SMF_REL, sessions, ctx)
        self.assertEqual(sessions[IMSI]["pdu_state"], "RELEASED")
        self.assertIsNone(sessions[IMSI]["pdu_ip"])

    def test_access_for_hides_cm_when_deregistered_and_ip_when_released(self):
        app._cm[IMSI] = "CM-IDLE"
        app._pdu[IMSI] = {
            "pdu_id": 1,
            "pdu_ip": None,
            "pdu_state": "RELEASED",
            "ctx": 15,
        }
        hidden = app.access_for(IMSI, "5GMM-DEREGISTERED")
        self.assertIsNone(hidden["cm_state"])
        self.assertEqual(hidden["pdu_state"], "RELEASED")
        self.assertIsNone(hidden["pdu_ip"])
        app._cm[IMSI] = "CM-CONNECTED"
        app._pdu[IMSI] = {
            "pdu_id": 1,
            "pdu_ip": "10.0.0.6",
            "pdu_state": "ACTIVE",
            "ctx": 15,
        }
        shown = app.access_for(IMSI, "5GMM-REGISTERED")
        self.assertEqual(shown["cm_state"], "CM-CONNECTED")
        self.assertEqual(shown["pdu_ip"], "10.0.0.6")
        self.assertEqual(shown["pdu_id"], 1)

    def test_deregistered_clears_stale_active_pdu(self):
        app._pdu[IMSI] = {
            "pdu_id": 1,
            "pdu_ip": "10.0.0.8",
            "pdu_state": "ACTIVE",
            "ctx": 21,
        }
        hidden = app.access_for(IMSI, "5GMM-DEREGISTERED")
        self.assertIsNone(hidden["cm_state"])
        self.assertEqual(hidden["pdu_state"], "RELEASED")
        self.assertIsNone(hidden["pdu_ip"])
        again = app.access_for(IMSI, "5GMM-REGISTERED")
        self.assertEqual(again["pdu_state"], "RELEASED")
        self.assertIsNone(again["pdu_ip"])

    def test_release_binds_supi_without_prior_context_id(self):
        sessions: dict = {}
        ctx: dict[int, str] = {}
        app.apply_smf_sessions(SMF_UP, sessions, ctx)
        late = """
[smf_api] [info] smf_ref 99, method release
[smf_app] [debug] Retrieve SMF context with SUPI imsi-001010000000001
[smf_app] [info] PDU Session Release SM Context accepted by UPFs
"""
        # The live context id is 15; a release that only names a new ref
        # still follows the SUPI on the retrieve line.
        sessions[IMSI]["ctx"] = 99
        app.apply_smf_sessions(late, sessions, {})
        self.assertEqual(sessions[IMSI]["pdu_state"], "RELEASED")


class NasTraceTest(unittest.TestCase):
    def setUp(self):
        app._nas.clear()
        app._cm.clear()
        app._ngap_owner.clear()
        app._nas_proc_imsi = None
        app._nas_last_reg = None
        app._nas_dereg_pending = False
        app._nas_dereg_accept = False
        app._nas_dereg_ts = ""
        app._nas_dereg_log = ""
        app._nas_cleared_at = ""
        app._nas_clear_loaded = True

    def test_registration_pdu_and_n2_release(self):
        log = "\n".join(
            [
                "2026-12-12T02:35:01.100000000Z [amf_n1] [info] Associating SUPI "
                "(imsi-001010000000001) with NAS context",
                "2026-12-12T02:35:01.200000000Z [amf_n1] [debug] Sending Authentication Request with RAND",
                "2026-12-12T02:35:01.400000000Z [amf_n1] [debug] Authentication successful by network!",
                "2026-12-12T02:35:01.500000000Z [amf_n1] [debug] Start Security Mode Control procedure",
                "2026-12-12T02:35:01.700000000Z [amf_n1] [debug] Handling Security Mode Complete ...",
                "2026-12-12T02:35:02.000000000Z [amf_n1] [info] UE (IMSI 001010000000001, "
                "GUTI 00101010041302146716, current RAN ID 1, current AMF ID 15) "
                "has been registered to the network",
                "2026-12-12T02:35:02.100000000Z [amf_n1] [debug] Received Registration Complete message, processing",
                "2026-12-12T02:35:02.400000000Z [amf_sbi] [debug] Handle PDU Session Establishment Request "
                "(SUPI imsi-001010000000001, PDU Session ID 1)",
            ]
        )
        app.apply_amf_access_log(TABLE + "\n", app._cm, app._ngap_owner)
        app.apply_nas_trace(log)
        names = [e["name"] for e in app._nas[IMSI]]
        self.assertEqual(
            names,
            [
                "Registration Request",
                "Authentication Request",
                "Authentication Response",
                "Security Mode Command",
                "Security Mode Complete",
                "Registration Accept",
                "Registration Complete",
                "PDU Session Establishment Request",
            ],
        )
        self.assertEqual(app._nas[IMSI][0]["t"], "2026-12-12T02:35:01")
        self.assertIn("GUTI", app._nas[IMSI][5]["detail"])
        app.apply_smf_sessions(SMF_UP, {}, {})
        self.assertEqual(app._nas[IMSI][-1]["name"], "PDU Session Establishment Accept")
        self.assertIn("10.0.0.6", app._nas[IMSI][-1]["detail"])
        self.assertEqual(app._nas[IMSI][-1]["src"], "SMF")
        app.apply_nas_trace(log)
        self.assertEqual(
            [e["name"] for e in app._nas[IMSI]].count("Registration Request"),
            1,
        )
        app.apply_nas_trace(REL + "\n")
        self.assertEqual(app._nas[IMSI][-1]["name"], "UE Context Release")
        self.assertEqual(app._nas[IMSI][-1]["layer"], "N2")
        self.assertEqual(app._nas[IMSI][-1]["src"], "gNB")
        self.assertIn("RAN UE NGAP ID 1", app._nas[IMSI][-1]["detail"])
        shown = app.access_for(IMSI, "5GMM-REGISTERED")
        self.assertIn("UE Context Release", [e["name"] for e in shown["nas"]])

    def test_deregistration_accept_versus_switch_off(self):
        app.apply_nas_trace(
            "\n".join(
                [
                    "Handling UE-initiated De-registration Request",
                    "De-registration Accept message buffer",
                    "Deleted nas_context associated SUPI imsi-001010000000001",
                ]
            )
        )
        self.assertEqual(
            [e["name"] for e in app._nas[IMSI][-2:]],
            ["Deregistration Request", "Deregistration Accept"],
        )
        self.assertEqual(app._nas[IMSI][-2]["src"], "UE")
        self.assertEqual(app._nas[IMSI][-2]["dst"], "AMF")
        app._nas.clear()
        app.apply_nas_trace(
            "\n".join(
                [
                    "Handling UE-initiated De-registration Request",
                    "De-registration Type 0x9",
                    "Deleted nas_context associated SUPI imsi-001010000000001",
                ]
            )
        )
        self.assertEqual(app._nas[IMSI][-1]["name"], "Deregistration Request")
        self.assertIn("switch-off", app._nas[IMSI][-1]["detail"])
        self.assertEqual(app._nas[IMSI][-1]["src"], "UE")
        self.assertEqual(app._nas[IMSI][-1]["dst"], "AMF")

    def test_nas_timeline_is_chronological_newest_last(self):
        app._nas[IMSI] = [
            {
                "t": "2026-12-12T03:00:02",
                "name": "Registration Accept",
                "detail": "",
                "content": "Registration Accept",
                "src": "AMF",
                "dst": "UE",
                "layer": "N1",
                "path": "",
                "log": "",
            },
            {
                "t": "2026-12-12T03:00:01",
                "name": "Registration Request",
                "detail": "",
                "content": "Registration Request",
                "src": "UE",
                "dst": "AMF",
                "layer": "N1",
                "path": "",
                "log": "",
            },
        ]
        rows = app.nas_timeline({"gnbs": [{"name": "gnbCQ001"}]}, {IMSI: "5gCQ01"})
        self.assertEqual(
            [row["name"] for row in rows],
            ["Registration Request", "Registration Accept"],
        )
        self.assertEqual(rows[-1]["t"], "2026-12-12T03:00:02")

    def test_merge_keeps_nas_on_the_ue_row(self):
        with open(app.__file__, encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("def merge_ues")
        body = src[start:src.index("\nclass OpBusy", start)]
        self.assertIn('"nas": nas_timeline(lab, names)', body)
        self.assertNotIn('"nas": access["nas"]', body)

    def test_repeated_smf_dump_keeps_one_pdu_accept(self):
        app.apply_nas_trace(
            "Associating SUPI (imsi-001010000000001) with NAS context\n"
            "UE (IMSI 001010000000001, GUTI 00101010041302146716, "
            "current RAN ID 1, current AMF ID 15) has been registered to the network\n"
        )
        app.apply_smf_sessions(
            "2026-12-12T03:02:18.000000000Z " + SMF_UP,
            {},
            {},
        )
        app.apply_smf_sessions(
            "2026-12-12T03:10:00.000000000Z " + SMF_UP,
            {},
            {},
        )
        names = [e["name"] for e in app._nas[IMSI]]
        self.assertIn("Registration Accept", names)
        self.assertEqual(names.count("PDU Session Establishment Accept"), 1)
        app.apply_nas_trace(
            "2026-12-12T03:28:41.000000000Z [amf_sbi] [debug] "
            "Handle PDU Session Establishment Request "
            "(SUPI imsi-001010000000001, PDU Session ID 1)\n"
        )
        app.apply_smf_sessions(
            "2026-12-12T03:28:55.000000000Z " + SMF_UP,
            {},
            {},
        )
        names = [e["name"] for e in app._nas[IMSI]]
        self.assertEqual(names.count("PDU Session Establishment Accept"), 2)
        app._nas.clear()
        app.apply_nas_trace(
            "2026-12-12T03:21:56.000000000Z [amf_sbi] [debug] "
            "Handle PDU Session Establishment Request "
            "(SUPI imsi-001010000000001, PDU Session ID 1)\n"
            "2026-12-12T03:28:41.000000000Z [amf_sbi] [debug] "
            "Handle PDU Session Establishment Request "
            "(SUPI imsi-001010000000001, PDU Session ID 1)\n"
        )
        def stamped(ts, text):
            return "".join(ts + line for line in text.splitlines(True))

        app.apply_smf_sessions(
            stamped("2026-12-12T03:21:57.000000000Z ", SMF_UP)
            + stamped("2026-12-12T03:28:55.000000000Z ", SMF_UP),
            {},
            {},
        )
        names = [e["name"] for e in app._nas[IMSI]]
        self.assertEqual(names.count("PDU Session Establishment Accept"), 2)

    def test_context_release_keeps_the_pair_from_that_dump(self):
        later = TABLE.replace("0x01", "0x02").replace("0x0F", "0x10")
        app.apply_nas_trace(TABLE + "\n" + REL + "\n" + later)
        names = [e["name"] for e in app._nas[IMSI]]
        self.assertIn("UE Context Release", names)
        release = next(e for e in app._nas[IMSI] if e["name"] == "UE Context Release")
        self.assertIn("AMF UE NGAP ID 15", release["detail"])

    def test_clear_hides_earlier_nas_and_keeps_later_lines(self):
        import tempfile
        from pathlib import Path

        app.apply_nas_trace(
            "2026-12-12T03:33:46.000000000Z [amf_n1] [debug] "
            "Handling UE-initiated De-registration Request\n"
            "2026-12-12T03:33:46.000000000Z [amf_n1] [debug] "
            "De-registration Accept message buffer\n"
            "2026-12-12T03:33:46.000000000Z [amf_n1] [debug] "
            "Deleted nas_context associated SUPI imsi-001010000000001\n"
        )
        self.assertTrue(app._nas[IMSI])
        previous = app.NAS_CLEAR_PATH
        with tempfile.TemporaryDirectory() as tmp:
            app.NAS_CLEAR_PATH = Path(tmp) / "nas-clear.json"
            try:
                cleared = app.clear_nas()
                self.assertEqual(app._nas, {})
                self.assertEqual(cleared["cleared_at"], app._nas_cleared_at)
                app.apply_nas_trace(
                    "2026-12-12T03:33:46.000000000Z [amf_n1] [debug] "
                    "Handling UE-initiated De-registration Request\n"
                    "2026-12-12T03:33:46.000000000Z [amf_n1] [debug] "
                    "De-registration Accept message buffer\n"
                    "2026-12-12T03:33:46.000000000Z [amf_n1] [debug] "
                    "Deleted nas_context associated SUPI imsi-001010000000001\n"
                )
                self.assertEqual(app._nas.get(IMSI) or [], [])
                later = "2099-01-01T00:00:00"
                app.apply_nas_trace(
                    later + ".000000000Z [amf_n1] [debug] "
                    "Key for PDU Session context: SUPI imsi-001010000000001\n"
                )
                self.assertEqual(app._nas[IMSI][-1]["name"], "Service Request")
                self.assertEqual(app._nas[IMSI][-1]["t"], later)
            finally:
                app.NAS_CLEAR_PATH = previous

    def test_nas_csv_keeps_columns_and_quotes_commas(self):
        raw = app.nas_csv(
            [
                {
                    "t": "2026-12-12T03:33:46",
                    "ue": "5gCQ01",
                    "imsi": "001010000000101",
                    "src": "5gCQ01",
                    "dst": "AMF",
                    "layer": "N1",
                    "name": "Deregistration Request",
                    "content": "UE 发起, normal",
                    "path": "UE → gNB → AMF",
                }
            ]
        ).decode("utf-8")
        self.assertTrue(raw.startswith("\ufeff"))
        self.assertIn("时间,UE,IMSI,源,目的,层,消息,内容,路径", raw)
        self.assertIn('"UE 发起, normal"', raw)

    def test_service_request_names_the_supi(self):
        app.apply_nas_trace(
            "2026-12-12T02:40:00.000000000Z [amf_n1] [debug] "
            "Key for PDU Session context: SUPI imsi-001010000000001\n"
        )
        self.assertEqual(app._nas[IMSI][-1]["name"], "Service Request")
        self.assertEqual(app._nas[IMSI][-1]["t"], "2026-12-12T02:40:00")
        shown = app.access_for(IMSI, "5GMM-REGISTERED")
        self.assertEqual(shown["nas"][-1]["t"], "2026-12-12T02:40:00")


class CoreOpsTest(unittest.TestCase):
    def test_session_clear_restarts_upf_then_smf_and_leaves_amf(self):
        plan = app.reset_plan("sessions")
        self.assertEqual(plan, [app.UPF_CONTAINER, app.SMF_CONTAINER])
        self.assertNotIn(app.AMF_CONTAINER, plan)
        self.assertEqual(app.reset_plan("clear"), plan)
        self.assertEqual(app.reset_plan("pdu"), plan)

    def test_single_nf_reset(self):
        self.assertEqual(app.reset_plan("upf"), [app.UPF_CONTAINER])
        self.assertEqual(app.reset_plan("smf"), [app.SMF_CONTAINER])
        self.assertEqual(app.reset_plan("amf"), [app.AMF_CONTAINER])

    def test_reset_plan_rejects_unknown_target(self):
        with self.assertRaises(ValueError):
            app.reset_plan("mysql")
        with self.assertRaises(ValueError):
            app.reset_plan("oai-upf; rm -rf /")

    def test_ready_line(self):
        self.assertTrue(app.container_ready_line("healthy\trunning"))
        self.assertTrue(app.container_ready_line("none\trunning"))
        self.assertFalse(app.container_ready_line("starting\trunning"))
        self.assertFalse(app.container_ready_line("unhealthy\trunning"))
        self.assertFalse(app.container_ready_line("healthy\texited"))
        self.assertFalse(app.container_ready_line("running"))

    def test_force_off_script_stops_watchdog_before_kill(self):
        script = app.ue_force_off_script("sine-user-5gCQ01")
        self.assertLess(
            script.index("touch /tmp/sine-ue-watch.stop"),
            script.index("docker update --restart=no"),
        )
        self.assertLess(script.index("--restart=no"), script.index("docker kill"))
        self.assertLess(script.index("docker kill"), script.index("docker rm -f"))
        self.assertIn("|| true", script)

    def test_force_off_rejects_client_container_names(self):
        for bad in ("oai-amf", "sine-user-5gCQ01;reboot", "sine-user-../x", ""):
            with self.assertRaises(ValueError):
                app.ue_force_off_script(bad)

    def test_force_off_argv_local_and_remote(self):
        local = app.ue_force_off_argv(
            "192.168.0.105", "sine-user-5gCQ01", local_ips={"192.168.0.105"}
        )
        self.assertEqual(local[0], "sh")
        self.assertNotIn("ssh", local)
        remote = app.ue_force_off_argv(
            "192.168.0.103", "sine-user-5gCQ01", local_ips={"192.168.0.105"}
        )
        self.assertEqual(remote[0], "ssh")
        self.assertIn("BatchMode=yes", remote)
        self.assertEqual(remote[-2], f"{app.UT_SSH_USER}@192.168.0.103")
        self.assertIn("sine-user-5gCQ01", remote[-1])
        self.assertNotIn("192.168.0.103;", remote[-1])
        with self.assertRaises(ValueError):
            app.ue_force_off_argv(
                "192.168.0.103;reboot", "sine-user-5gCQ01", local_ips=set()
            )

    def test_canonical_container_falls_back_to_sine_user_name(self):
        self.assertEqual(app.canonical_ue_container("sine-user-5gCQ01", "5gCQ01"), "sine-user-5gCQ01")
        self.assertEqual(app.canonical_ue_container("", "5gCQ01"), "sine-user-5gCQ01")
        with self.assertRaises(ValueError):
            app.canonical_ue_container("oai-amf", "")


if __name__ == "__main__":
    unittest.main()
