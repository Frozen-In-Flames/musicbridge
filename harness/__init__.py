"""MusicBridge protocol test harness: simulated Unity and AbletonOSC endpoints.

Message-level simulation only. Real Unity and real Ableton Live are UNPROVEN.
"""
from .osc import encode, parse
from .sim import (QUANTIZE_TO_LIVE, SimulatedAbletonOSC, SimulatedUnitySide,
                  loopback_pair, quantize_beats)

__all__ = ["encode", "parse", "QUANTIZE_TO_LIVE", "SimulatedAbletonOSC",
           "SimulatedUnitySide", "loopback_pair", "quantize_beats"]
