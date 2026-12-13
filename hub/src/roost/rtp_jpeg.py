import struct
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class RtpJpegFrame:
    timestamp: int
    type: int
    width: int
    height: int
    precision: int
    tables: bytes
    scan: bytes
    first_received_us: int


def packetize_frame(frame: RtpJpegFrame, ssrc: int, sequence: int):
    if len(frame.tables) != 128 or not frame.scan:
        raise ValueError("Expected an 8-bit quantization pair and a nonempty scan")
    packets = []
    offset = 0
    while offset < len(frame.scan):
        header = bytes([0]) + offset.to_bytes(3, "big") + bytes([frame.type, 255, frame.width, frame.height])
        if offset == 0:
            header += bytes([0, frame.precision]) + len(frame.tables).to_bytes(2, "big") + frame.tables
        chunk = frame.scan[offset:offset + 1200 - len(header)]
        marker = offset + len(chunk) == len(frame.scan)
        rtp = (
            bytes([0x80, 26 | (0x80 if marker else 0)])
            + (sequence & 0xFFFF).to_bytes(2, "big")
            + (frame.timestamp & 0xFFFFFFFF).to_bytes(4, "big")
            + (ssrc & 0xFFFFFFFF).to_bytes(4, "big")
            + header
            + chunk
        )
        packets.append(rtp)
        sequence = (sequence + 1) & 0xFFFF
        offset += len(chunk)
    return packets


class RtpJpegReassembler:
    def __init__(self) -> None:
        self.timestamp: Optional[int] = None
        self.latest_timestamp: Optional[int] = None
        self.ssrc: Optional[int] = None
        self.completed: Optional[Tuple[int, int]] = None
        self.dropped_partial = 0
        self.dropped_stale = 0
        self.invalid_packets = 0
        self.drop_debug = None
        self.last_offset = None
        self.last_quality = None
        self.last_table_size = None
        self.parts: Dict[int, Tuple[bytes, bool]] = {}
        self._reset()

    def _reset(self, drop: bool = False) -> None:
        if drop and self.timestamp is not None:
            self.dropped_partial += 1
            self.drop_debug = (self.timestamp, self.expected_offset, self.last_offset, self.last_quality, self.last_table_size, self.have_first, self.seen[-12:])
        self.timestamp = None
        self.type = 0
        self.width = 0
        self.height = 0
        self.precision = 0
        self.tables = b""
        self.parts = {}
        self.seen = []
        self.scan = bytearray()
        self.expected_offset = 0
        self.final_offset: Optional[int] = None
        self.have_first = False
        self.first_received_us = 0
        self.last_packet_at = 0.0

    def feed(self, packet: bytes, received_us: int) -> Optional[RtpJpegFrame]:
        if len(packet) < 20 or packet[0] & 0xC0 != 0x80 or packet[1] & 0x7F != 26:
            self.invalid_packets += 1
            return None
        rtp_offset = 12 + (packet[0] & 0x0F) * 4
        if packet[0] & 0x10:
            if len(packet) < rtp_offset + 4:
                self.invalid_packets += 1
                return None
            rtp_offset += 4 + int.from_bytes(packet[rtp_offset + 2:rtp_offset + 4], "big") * 4
        if len(packet) < rtp_offset + 8:
            self.invalid_packets += 1
            return None
        timestamp = int.from_bytes(packet[4:8], "big")
        ssrc = int.from_bytes(packet[8:12], "big")
        offset = int.from_bytes(packet[rtp_offset + 1:rtp_offset + 4], "big")
        frame_type = packet[rtp_offset + 4]
        quality = packet[rtp_offset + 5]
        width = packet[rtp_offset + 6]
        height = packet[rtp_offset + 7]
        self.last_offset = offset
        self.last_quality = quality
        if self.completed == (ssrc, timestamp):
            return None
        if self.ssrc is not None and ssrc != self.ssrc:
            self._reset(drop=True)
            self.latest_timestamp = None
        if self.latest_timestamp is not None and timestamp != self.latest_timestamp and ssrc == self.ssrc:
            delta = (timestamp - self.latest_timestamp + 2**31) % 2**32 - 2**31
            if delta < 0:
                self.dropped_stale += 1
                return None
            self._reset(drop=True)
        if self.timestamp is None or ssrc != self.ssrc or time.monotonic() - self.last_packet_at > 1.0:
            self._reset(drop=True)
            self.timestamp = timestamp
            self.latest_timestamp = timestamp
            self.ssrc = ssrc
            self.type = frame_type
            self.width = width
            self.height = height
            self.first_received_us = received_us
        if (frame_type != self.type or width != self.width or height != self.height or quality != 255 or frame_type > 1):
            self.invalid_packets += 1
            self._reset(drop=True)
            return None
        header_size = 8
        if offset == 0:
            if len(packet) < rtp_offset + 12:
                self.invalid_packets += 1
                return None
            precision = packet[rtp_offset + 9]
            table_size = int.from_bytes(packet[rtp_offset + 10:rtp_offset + 12], "big")
            self.last_table_size = table_size
            if precision != 0 or table_size != 128 or len(packet) < rtp_offset + 140:
                self.invalid_packets += 1
                return None
            if self.have_first:
                return None
            self.precision = precision
            self.tables = packet[rtp_offset + 12:rtp_offset + 140]
            self.have_first = True
            self.first_received_us = received_us
            header_size = 140
        if len(packet) - rtp_offset > 1200:
            self.invalid_packets += 1
            return None
        self.seen.append((int.from_bytes(packet[2:4], "big"), offset, len(packet) - rtp_offset - header_size))
        if offset not in self.parts:
            self.parts[offset] = (packet[rtp_offset + header_size:], bool(packet[1] & 0x80))
        self.last_packet_at = time.monotonic()
        while self.expected_offset in self.parts:
            payload, marker = self.parts.pop(self.expected_offset)
            self.scan.extend(payload)
            self.expected_offset += len(payload)
            if marker:
                self.final_offset = self.expected_offset
        if self.have_first and self.final_offset is not None and self.expected_offset == self.final_offset:
            frame = RtpJpegFrame(
                self.timestamp,
                self.type,
                self.width,
                self.height,
                self.precision,
                self.tables,
                bytes(self.scan),
                self.first_received_us,
            )
            self.completed = (ssrc, timestamp)
            self._reset()
            return frame
        return None
