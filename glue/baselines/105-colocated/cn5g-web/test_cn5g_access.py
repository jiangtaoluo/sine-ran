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
