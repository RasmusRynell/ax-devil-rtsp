"""Map one H.264/H.265 RTP timeline to camera time."""

from __future__ import annotations

import struct
from enum import Enum
from time import monotonic, time_ns
from typing import NamedTuple

_RATE = 90_000
_ABAC_SECONDS = 10
_SR_SECONDS = 30
_SECOND = 1_000_000_000
_SR_MAX_SKEW = 86_400 * _SECOND


class CaptureTimeSource(Enum):
    """How a video sample got its Unix capture time."""

    ABAC = "abac"
    ABAC_RTP = "abac_rtp"
    RTCP_SR = "rtcp_sr"


class CaptureTime(NamedTuple):
    ns: int | None
    source: CaptureTimeSource | None


def ntp_to_unix_ns(seconds: int, fraction: int) -> int | None:
    """Reject zero and relative NTP clocks (RFC 3550 §6.4.1) instead of guessing an era."""
    if seconds < 0x8000_0000:
        return None
    return (seconds - 2_208_988_800) * _SECOND + ((fraction * _SECOND) >> 32)


def _ticks(timestamp: int, origin: int) -> int:
    # Presentation order can differ from packet order, including across wrap.
    return ((timestamp - origin + (1 << 31)) & 0xFFFF_FFFF) - (1 << 31)


class _Anchor(NamedTuple):
    timestamp: int
    ns: int
    received: float

    def valid(self, timestamp: int, now: float, seconds: int) -> bool:
        return now - self.received <= seconds and abs(_ticks(timestamp, self.timestamp)) <= seconds * _RATE

    def project(self, timestamp: int) -> int:
        return self.ns + _ticks(timestamp, self.timestamp) * _SECOND // _RATE

    def discontinuity(self, timestamp: int, ns: int) -> bool:
        return abs(self.project(timestamp) - ns) > _SECOND


class VideoClock:
    """Keep independent direct and sender-report anchors, never chaining estimates."""

    def __init__(self) -> None:
        self._ssrc: int | None = None
        self._abac: _Anchor | None = None
        self._sr: _Anchor | None = None
        self._previous: int | None = None

    def sender_report(self, ssrc: int, seconds: int, fraction: int, timestamp: int) -> None:
        ns = ntp_to_unix_ns(seconds, fraction)
        if ns is None or self._ssrc not in (None, ssrc) or abs(ns - time_ns()) > _SR_MAX_SKEW:
            return
        now = monotonic()
        if self._sr and now - self._sr.received <= _SR_SECONDS:
            if self._sr.discontinuity(timestamp, ns):
                self._abac = None
            elif ns <= self._sr.ns:
                return
        self._ssrc = ssrc
        self._sr = _Anchor(timestamp, ns, now)

    def resolve(self, ssrc: int, timestamp: int, direct_ns: int | None) -> CaptureTime:
        now = monotonic()
        if self._ssrc != ssrc or (
            self._previous is not None and abs(_ticks(timestamp, self._previous)) > _SR_SECONDS * _RATE
        ):
            self._abac = self._sr = None
        self._ssrc = ssrc
        self._previous = timestamp
        if self._abac and not self._abac.valid(timestamp, now, _ABAC_SECONDS):
            self._abac = None
        if self._sr and not self._sr.valid(timestamp, now, _SR_SECONDS):
            self._sr = None
        if direct_ns is not None:
            if self._abac and self._abac.discontinuity(timestamp, direct_ns):
                self._abac = self._sr = None
            if self._sr and self._sr.discontinuity(timestamp, direct_ns):
                self._sr = None
            if self._abac is None or _ticks(timestamp, self._abac.timestamp) > 0:
                self._abac = _Anchor(timestamp, direct_ns, now)
            return CaptureTime(direct_ns, CaptureTimeSource.ABAC)
        if self._abac:
            return CaptureTime(self._abac.project(timestamp), CaptureTimeSource.ABAC_RTP)
        if self._sr:
            return CaptureTime(self._sr.project(timestamp), CaptureTimeSource.RTCP_SR)
        return CaptureTime(None, None)


def process_rtcp(packet: bytes, clock: VideoClock | None) -> bool:
    """Consume video sender reports and return whether any compound member is BYE."""
    offset = 0
    while offset + 4 <= len(packet):
        flags, kind, length = struct.unpack_from("!BBH", packet, offset)
        end = offset + 4 * (length + 1)
        if end > len(packet) or flags >> 6 != 2:
            break
        if kind == 203:
            return True
        if kind == 200 and clock is not None:
            padding = packet[end - 1] if flags & 0x20 else 0
            minimum = 28 + 24 * (flags & 31)
            if end - offset - padding >= minimum and (not flags & 0x20 or (padding and padding % 4 == 0)):
                clock.sender_report(*struct.unpack_from("!IIII", packet, offset + 4))
        offset = end
    return False
