import socket
import struct
import unittest

from harness import (QUANTIZE_TO_LIVE, SimulatedAbletonOSC, encode,
                     loopback_pair, parse, quantize_beats)


class OscCodecTests(unittest.TestCase):
    def test_roundtrip_types(self):
        pkt = encode("/live/device/set/parameter/value", 1, 0, 2, 0.5)
        [(addr, args)] = parse(pkt)
        self.assertEqual(addr, "/live/device/set/parameter/value")
        self.assertEqual(args[:3], [1, 0, 2])
        self.assertAlmostEqual(args[3], 0.5)

    def test_roundtrip_string_bool_null(self):
        [(addr, args)] = parse(encode("/x", "Drums", True, False, None))
        self.assertEqual(args, ["Drums", True, False, None])

    def test_alignment(self):
        for addr in ("/a", "/ab", "/abc", "/abcd", "/live/song/get/tempo"):
            self.assertEqual(len(encode(addr, 1.0)) % 4, 0, addr)

    def test_bundle(self):
        inner = encode("/live/song/get/beat", 8)
        bundle = b"#bundle\x00" + b"\x00" * 8 + struct.pack(">i", len(inner)) + inner
        self.assertEqual(parse(bundle), [("/live/song/get/beat", [8])])

    def test_malformed_packets_dropped(self):
        # Truncated packet from the README first-run check.
        self.assertEqual(parse(b"/live/song/get/tempo\x00\x00\x00\x00,f"), [])
        self.assertEqual(parse(b"\xff\xfe garbage"), [])
        self.assertEqual(parse(b""), [])
        self.assertEqual(parse(encode("/x", 1)[:6]), [])  # cut mid-string
        unknown_tag = b"/x\x00\x00" + b",z\x00\x00" + b"\x00\x00\x00\x01"
        self.assertEqual(parse(unknown_tag), [])


class QuantizeTests(unittest.TestCase):
    def test_live_enum_values(self):
        self.assertEqual(QUANTIZE_TO_LIVE,
                         {"None": 0, "Beat": 7, "Bar": 4, "TwoBars": 3, "FourBars": 2})

    def test_beats(self):
        self.assertEqual(quantize_beats("Bar", 4), 4)
        self.assertEqual(quantize_beats("TwoBars", 3), 6)
        self.assertEqual(quantize_beats("None", 4), 0)


class LoopbackTests(unittest.TestCase):
    """Simulated Unity side <-> simulated AbletonOSC, in memory."""

    def setUp(self):
        self.unity, self.live = loopback_pair(
            SimulatedAbletonOSC(tempo=128.0, tracks=("Drums", "Bass", "Keys"),
                                scenes=4, clips={0: ["Intro", None, "Drop", "Outro"],
                                                 1: ["Sub", "Sub2", None, None],
                                                 2: ["Pad", "Pad2", "Lead", None]}))

    def connect(self):
        self.unity.poll()  # /live/song/get/tempo until AbletonOSC answers

    def test_connection_and_mirror(self):
        self.assertFalse(self.unity.connected)
        self.connect()
        self.assertTrue(self.unity.connected)
        self.assertEqual(self.unity.tempo, 128.0)
        self.assertEqual(self.unity.track_names, ["Drums", "Bass", "Keys"])
        self.assertEqual(self.unity.scene_count, 4)
        self.assertEqual(self.unity.clip_names[0], ["Intro", "", "Drop", "Outro"])
        self.assertEqual(self.unity.clip_names[1][2], "")  # OSC null slot

    def test_analysis_does_not_fake_connection(self):
        self.unity.receive_packet(self.live.analysis_packet(0.5, 0.4, 0.3, 0.2))
        self.assertFalse(self.unity.connected)  # only /live/* proves Live
        self.assertAlmostEqual(self.unity.analysis["rms"], 0.5)
        self.unity.receive_packet(self.live.onset_packet(0.9))
        self.assertAlmostEqual(self.unity.analysis["onset"], 0.9)
        self.assertFalse(self.unity.connected)

    def test_beat_and_bar_derivation(self):
        self.connect()
        for beat in range(9):
            self.unity.receive_packet(self.live.beat_packet(beat))
        self.assertEqual(self.unity.beats, list(range(9)))
        self.assertEqual(self.unity.bars, [0, 1, 2])

    def test_fire_scene_sets_quantization_first(self):
        self.connect()
        self.unity.fire_scene(2, "Bar")
        self.assertEqual(self.live.quantization, 4)
        self.assertEqual(self.live.fired, [("scene", 2)])
        sent = [a for a, _ in self.live.received]
        self.assertLess(sent.index("/live/song/set/clip_trigger_quantization"),
                        sent.index("/live/scene/fire"))

    def test_fire_clip_and_stop_track(self):
        self.connect()
        self.unity.fire_clip(1, 0, "Beat")
        self.assertEqual(self.live.quantization, 7)
        self.unity.stop_track(1, "TwoBars")
        self.assertEqual(self.live.quantization, 3)
        self.assertEqual(self.live.fired, [("clip", 1, 0), ("stop_track", 1)])

    def test_parameter_roundtrip_and_mapping_scale(self):
        self.connect()
        self.unity.push_mapping("health", 0.25, track=0, device=1, parameter=2,
                                game_min=0.0, game_max=1.0,
                                music_min=200.0, music_max=2000.0)
        self.assertAlmostEqual(self.live.parameters[(0, 1, 2)], 650.0)
        for reply in self.live.handle_packet(
                encode("/live/device/get/parameter/value", 0, 1, 2)):
            self.unity.receive_packet(reply)
        self.assertAlmostEqual(self.unity.parameters[(0, 1, 2)], 650.0)

    def test_tempo_and_transport(self):
        self.connect()
        self.unity.set_tempo(140.0)
        self.assertEqual(self.live.tempo, 140.0)
        self.unity.play(); self.assertTrue(self.live.playing)
        self.unity.stop(); self.assertFalse(self.live.playing)


class UdpLoopbackTests(unittest.TestCase):
    """Same protocol over real UDP sockets on 127.0.0.1 (ephemeral ports).
    The endpoints are still simulations, not Unity or Live."""

    def test_udp_roundtrip(self):
        live = SimulatedAbletonOSC(tempo=99.0)
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            try:
                server.bind(("127.0.0.1", 0)); client.bind(("127.0.0.1", 0))
            except PermissionError:
                self.skipTest("UDP sockets not permitted in this environment")
            server.settimeout(2); client.settimeout(2)
            try:
                client.sendto(encode("/live/song/get/tempo"), server.getsockname())
            except PermissionError:
                self.skipTest("UDP send not permitted in this environment")
            data, addr = server.recvfrom(4096)
            for reply in live.handle_packet(data):
                server.sendto(reply, addr)
            data, _ = client.recvfrom(4096)
            self.assertEqual(parse(data), [("/live/song/get/tempo", [99.0])])
        finally:
            server.close(); client.close()


if __name__ == "__main__":
    unittest.main()
