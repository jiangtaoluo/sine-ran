#!/usr/bin/env python3
"""Wedged rfsim clients are the ones the gNB is still retransmitting to."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reap  # noqa: E402


# Captured on the gNB while 5gCQ01's new TCP sat at 30 bytes and a removed
# UE's socket was still being retransmitted.
SAMPLE = """
State Recv-Q Send-Q        Local Address:Port          Peer Address:Port Process
ESTAB 0      0      [::ffff:10.51.1.254]:4043 [::ffff:172.16.0.123]:34802
	 cubic wscale:7,7 rto:204 rtt:0.566/0.245 mss:1398 pmtu:1500 rcvmss:536 advmss:1448 cwnd:10 bytes_sent:30 bytes_acked:30 segs_out:2 segs_in:4 data_segs_out:2 send 197597173bps lastsnd:121344 lastrcv:121344 lastack:121344 pacing_rate 394845536bps delivery_rate 31682712bps delivered:3 app_limited rcv_space:14480 rcv_ssthresh:64088 minrtt:0.353
ESTAB 0      157714 [::ffff:10.51.1.254]:4043 [::ffff:172.16.0.203]:55322
	 cubic wscale:7,7 rto:52224 backoff:8 rtt:1.926/0.026 ato:40 mss:1398 pmtu:1500 rcvmss:1398 advmss:1448 cwnd:1 ssthresh:58 bytes_sent:1253358656 bytes_retrans:3298692 bytes_acked:1249943930 bytes_received:1249884244 segs_out:1284786 segs_in:1122075 data_segs_out:897236 data_segs_in:897118 send 5806854bps lastsnd:15408 lastrcv:360700 lastack:360700 pacing_rate 578099976bps delivery_rate 438899288bps delivered:894805 busy:510268ms unacked:83 retrans:1/2362 lost:83 dsack_dups:13 reordering:46 reord_seen:316 rcv_rtt:1.25 rcv_space:153730 rcv_ssthresh:1395020 notsent:41680 minrtt:0.189
"""

LIVE = """
ESTAB 0      0      10.51.1.254:4043 172.16.0.123:34802
	 cubic lastrcv:2 lastsnd:2 bytes_sent:9000000 bytes_received:8000000
"""


class ReapTests(unittest.TestCase):
    def test_only_the_retransmitting_client_is_wedged(self):
        doomed = reap.wedged_flows(SAMPLE)
        self.assertEqual(len(doomed), 1)
        self.assertEqual(doomed[0].peer_ip, "172.16.0.203")
        self.assertEqual(doomed[0].peer_port, 55322)
        self.assertEqual(doomed[0].send_q, 157714)

    def test_waiting_ue_is_kept(self):
        flows = reap.parse_flows(SAMPLE)
        waiting = [flow for flow in flows if flow.peer_ip == "172.16.0.123"]
        self.assertEqual(len(waiting), 1)
        self.assertFalse(waiting[0].wedged())

    def test_live_iq_is_kept(self):
        self.assertEqual(reap.wedged_flows(LIVE), [])

    def test_short_silence_is_kept(self):
        text = SAMPLE.replace("lastrcv:360700", "lastrcv:5000")
        self.assertEqual(reap.wedged_flows(text), [])

    def test_handover_blackhole_is_kept(self):
        # FDL programming observed at 30–45 s, with Send-Q already high.
        text = SAMPLE.replace("lastrcv:360700", "lastrcv:45000")
        self.assertEqual(reap.wedged_flows(text), [])


if __name__ == "__main__":
    unittest.main()
