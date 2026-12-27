"""Protocol simulation of both MusicBridge endpoints.

SimulatedAbletonOSC answers the addresses MusicBridge.cs sends, with the
reply shapes the C# LiveBackend.Handle expects (ids prepended, empty clip
slots as OSC null, is_playing as bool). SimulatedUnitySide reproduces the
message-level behavior of the Live backend and mapping layer: connection
evidence only from /live/* traffic, beat/bar derivation, quantization enum
values, parameter scaling, and the /mb/* analysis feed.

This simulates messages. It is not Unity and it is not Ableton Live.
"""
from __future__ import annotations

from .osc import encode, parse

# Ableton clip_trigger_quantization enum, as in QuantizeUtil.ToLive.
QUANTIZE_TO_LIVE = {"None": 0, "Beat": 7, "Bar": 4, "TwoBars": 3, "FourBars": 2}
QUANTIZE_BEATS = {"None": 0, "Beat": 1, "Bar": None, "TwoBars": None, "FourBars": None}


def quantize_beats(q: str, beats_per_bar: int) -> int:
    return {"None": 0, "Beat": 1, "Bar": beats_per_bar,
            "TwoBars": beats_per_bar * 2, "FourBars": beats_per_bar * 4}[q]


class SimulatedAbletonOSC:
    """In-memory Live set behind the AbletonOSC address surface."""

    def __init__(self, tempo=120.0, beats_per_bar=4,
                 tracks=("Drums", "Bass"), scenes=3,
                 clips=None):
        self.tempo = float(tempo)
        self.beats_per_bar = beats_per_bar
        self.tracks = list(tracks)
        self.scenes = scenes
        self.clips = clips or {t: [f"S{s}_T{t}" for s in range(scenes)]
                                for t in range(len(self.tracks))}
        self.playing = False
        self.quantization = 0
        self.parameters = {}          # (track, device, parameter) -> value
        self.listeners = set()        # (track, device, parameter)
        self.fired = []               # ("scene", i) / ("clip", t, c) / ("stop_track", t)
        self.received = []            # every (address, args) seen

    def handle_packet(self, data: bytes) -> list:
        """One UDP packet in, list of reply packets out."""
        replies = []
        for addr, args in parse(data):
            self.received.append((addr, args))
            reply = self._handle(addr, args)
            if reply is not None:
                replies.append(encode(reply[0], *reply[1]))
        return replies

    def _handle(self, addr, args):
        if addr == "/live/song/get/tempo":
            return (addr, [self.tempo])
        if addr == "/live/song/set/tempo":
            self.tempo = float(args[0]); return None
        if addr == "/live/song/get/is_playing":
            return (addr, [bool(self.playing)])
        if addr == "/live/song/get/signature_numerator":
            return (addr, [self.beats_per_bar])
        if addr == "/live/song/get/num_scenes":
            return (addr, [self.scenes])
        if addr == "/live/song/get/track_names":
            return (addr, list(self.tracks))
        if addr == "/live/track/get/clips/name":
            t = args[0]
            return (addr, [t] + list(self.clips.get(t, [])))
        if addr == "/live/song/set/clip_trigger_quantization":
            self.quantization = int(args[0]); return None
        if addr == "/live/scene/fire":
            self.fired.append(("scene", args[0])); self.playing = True; return None
        if addr == "/live/clip/fire":
            self.fired.append(("clip", args[0], args[1])); self.playing = True; return None
        if addr == "/live/track/stop_all_clips":
            self.fired.append(("stop_track", args[0])); return None
        if addr == "/live/song/start_playing":
            self.playing = True; return None
        if addr == "/live/song/stop_playing":
            self.playing = False; return None
        if addr == "/live/device/set/parameter/value":
            self.parameters[tuple(args[:3])] = float(args[3]); return None
        if addr == "/live/device/get/parameter/value":
            key = tuple(args[:3])
            return (addr, list(key) + [self.parameters.get(key, 0.0)])
        if addr == "/live/device/start_listen/parameter/value":
            self.listeners.add(tuple(args[:3])); return None
        if addr == "/live/device/stop_listen/parameter/value":
            self.listeners.discard(tuple(args[:3])); return None
        if addr.startswith("/live/song/start_listen/") or \
           addr.startswith("/live/song/stop_listen/"):
            return None
        return None

    def beat_packet(self, beat: int) -> bytes:
        return encode("/live/song/get/beat", beat)

    def analysis_packet(self, rms, low, mid, high) -> bytes:
        return encode("/mb/analysis", float(rms), float(low), float(mid), float(high))

    def onset_packet(self, strength) -> bytes:
        return encode("/mb/onset", float(strength))


class SimulatedUnitySide:
    """Message-level model of LiveBackend + mappings + analysis state."""

    def __init__(self, send):
        self._send = send             # callable(bytes) toward AbletonOSC
        self.connected = False
        self.playing = False
        self.tempo = 120.0
        self.beats_per_bar = 4
        self.beat_index = 0
        self.beats, self.bars = [], []
        self.track_names, self.scene_count, self.clip_names = [], 0, {}
        self.parameters = {}          # (t, d, p) -> value from Live
        self.analysis = {"rms": 0.0, "low": 0.0, "mid": 0.0, "high": 0.0, "onset": 0.0}
        self.game_vars = {}

    # --- outbound, mirroring LiveBackend methods ---
    def _tx(self, addr, *args):
        self._send(encode(addr, *args))

    def poll(self):
        self._tx("/live/song/get/tempo")

    def play(self): self._tx("/live/song/start_playing")
    def stop(self): self._tx("/live/song/stop_playing")
    def set_tempo(self, bpm): self._tx("/live/song/set/tempo", float(bpm))

    def fire_scene(self, scene, quantize="Bar"):
        self._tx("/live/song/set/clip_trigger_quantization", QUANTIZE_TO_LIVE[quantize])
        self._tx("/live/scene/fire", scene)

    def fire_clip(self, track, clip, quantize="Bar"):
        self._tx("/live/song/set/clip_trigger_quantization", QUANTIZE_TO_LIVE[quantize])
        self._tx("/live/clip/fire", track, clip)

    def stop_track(self, track, quantize="Bar"):
        self._tx("/live/song/set/clip_trigger_quantization", QUANTIZE_TO_LIVE[quantize])
        self._tx("/live/track/stop_all_clips", track)

    def set_parameter(self, track, device, parameter, value):
        self._tx("/live/device/set/parameter/value", track, device, parameter, float(value))

    def push_mapping(self, game_variable, value, track, device, parameter,
                     game_min=0.0, game_max=1.0, music_min=0.0, music_max=1.0):
        """GameVars -> Live parameter scaling (linear curve)."""
        t = (value - game_min) / (game_max - game_min) if game_max != game_min else 0.0
        t = max(0.0, min(1.0, t))
        self.set_parameter(track, device, parameter, music_min + (music_max - music_min) * t)

    # --- inbound, mirroring LiveBackend.Tick/Handle ---
    def receive_packet(self, data: bytes):
        for addr, args in parse(data):
            if addr.startswith("/live/"):
                if not self.connected:
                    self.connected = True
                    self._on_connected()
            self._handle(addr, args)

    def _on_connected(self):
        self._tx("/live/song/start_listen/beat")
        self._tx("/live/song/start_listen/is_playing")
        self._tx("/live/song/start_listen/tempo")
        self._tx("/live/song/get/tempo")
        self._tx("/live/song/get/is_playing")
        self._tx("/live/song/get/signature_numerator")
        self._tx("/live/song/get/track_names")
        self._tx("/live/song/get/num_scenes")

    def _handle(self, addr, args):
        if addr == "/mb/analysis" and len(args) >= 4:
            self.analysis.update(rms=args[0], low=args[1], mid=args[2], high=args[3])
        elif addr == "/mb/onset" and args:
            self.analysis["onset"] = max(self.analysis["onset"], args[0])
        elif not args:
            return
        elif addr == "/live/song/get/beat":
            self.beat_index = int(args[0]); self.beats.append(self.beat_index)
            if self.beats_per_bar > 0 and self.beat_index % self.beats_per_bar == 0:
                self.bars.append(self.beat_index // self.beats_per_bar)
        elif addr == "/live/song/get/tempo":
            self.tempo = float(args[0])
        elif addr == "/live/song/get/is_playing":
            self.playing = bool(args[0]) if isinstance(args[0], bool) else int(args[0]) != 0
        elif addr == "/live/song/get/signature_numerator":
            self.beats_per_bar = max(1, int(args[0]))
        elif addr == "/live/song/get/num_scenes":
            self.scene_count = int(args[0])
        elif addr == "/live/song/get/track_names":
            self.track_names = [str(a) for a in args]
            self.clip_names = {}
            for t in range(len(self.track_names)):
                self._tx("/live/track/get/clips/name", t)
        elif addr == "/live/track/get/clips/name":
            t = int(args[0])
            self.clip_names[t] = ["" if a is None else str(a) for a in args[1:]]
        elif addr == "/live/device/get/parameter/value" and len(args) >= 4:
            self.parameters[tuple(int(a) for a in args[:3])] = float(args[3])


def loopback_pair(ableton=None):
    """Wire a SimulatedUnitySide to a SimulatedAbletonOSC in memory."""
    ableton = ableton or SimulatedAbletonOSC()
    unity = None

    def send(data: bytes):
        for reply in ableton.handle_packet(data):
            unity.receive_packet(reply)

    unity = SimulatedUnitySide(send)
    return unity, ableton
