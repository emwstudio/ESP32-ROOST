from collections import deque
from dataclasses import dataclass
from typing import Deque, List, Optional, Tuple


@dataclass(frozen=True)
class MotionFrame:
    timestamp: float
    rgb: bytes
    source_timestamp: Optional[float] = None


@dataclass(frozen=True)
class Candidate:
    frames: Tuple[MotionFrame, ...]
    peak_motion: float
    arrival_at: float
    arrival_source_at: Optional[float] = None
    source_frame_seconds: float = 0.5

    @property
    def source_started_at(self) -> Optional[float]:
        return next((frame.source_timestamp for frame in self.frames if frame.source_timestamp is not None), None)

    @property
    def source_ended_at(self) -> Optional[float]:
        timestamp = next((frame.source_timestamp for frame in reversed(self.frames) if frame.source_timestamp is not None), None)
        return timestamp + self.source_frame_seconds if timestamp is not None else None

    @property
    def started_at(self) -> float:
        return self.arrival_at

    @property
    def ended_at(self) -> float:
        return self.frames[-1].timestamp

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.ended_at - self.started_at)

    @property
    def latest(self) -> MotionFrame:
        return self.frames[-1]


@dataclass(frozen=True)
class MotionEvent:
    kind: str
    candidate: Candidate


def expand_motion_frames(frames: Tuple[MotionFrame, ...], frame_seconds: float = 0.5, max_gap_seconds: float = 2.0) -> Tuple[MotionFrame, ...]:
    expanded = []
    for frame in frames:
        if expanded and frame.source_timestamp is not None and expanded[-1].source_timestamp is not None:
            delta = frame.source_timestamp - expanded[-1].source_timestamp
            if delta < 0:
                raise ValueError("Motion source timestamps moved backwards")
            if delta > max_gap_seconds:
                raise ValueError("Motion source gap exceeds two seconds")
            expanded.extend([expanded[-1]] * max(0, round(delta / frame_seconds) - 1))
        expanded.append(frame)
    return tuple(expanded)


class MotionDetector:
    def __init__(
        self,
        width: int = 640,
        height: int = 480,
        *,
        min_motion_frames: int = 2,
        quiet_frames: int = 4,
        max_candidate_frames: int = 24,
        cooldown_seconds: float = 20,
        max_event_seconds: Optional[float] = None,
    ) -> None:
        self.width = width
        self.height = height
        self.min_motion_frames = min_motion_frames
        self.quiet_frames = quiet_frames
        self.max_candidate_frames = max_candidate_frames
        self.cooldown_seconds = cooldown_seconds
        self.max_event_seconds = max_event_seconds
        self.reference: Optional[bytes] = None
        self.history: Deque[MotionFrame] = deque(maxlen=4)
        self.active: Optional[List[MotionFrame]] = None
        self.motion_frames = 0
        self.still_frames = 0
        self.peak_motion = 0.0
        self.last_finished = float("-inf")
        self.arrival_at = 0.0
        self.active_started_at: Optional[float] = None
        self.arrival_source_at: Optional[float] = None

    def _luma(self, rgb: bytes) -> bytes:
        return bytes(
            (red * 77 + green * 150 + blue * 29) >> 8
            for red, green, blue in zip(rgb[0::12], rgb[1::12], rgb[2::12])
        )

    def finish(self, timestamp: float) -> Optional[MotionEvent]:
        if self.active is None:
            return None
        candidate = Candidate(tuple(self.active), self.peak_motion, self.arrival_at, self.arrival_source_at)
        self.active = None
        self.active_started_at = None
        self.motion_frames = 0
        self.still_frames = 0
        self.last_finished = timestamp
        return MotionEvent("end", candidate)

    def process(self, timestamp: float, rgb: bytes, source_timestamp: Optional[float] = None) -> Optional[MotionEvent]:
        if len(rgb) != self.width * self.height * 3:
            raise ValueError("Unexpected RGB frame size")
        if self.active_started_at is not None and self.max_event_seconds is not None and timestamp - self.active_started_at >= self.max_event_seconds:
            return self.finish(timestamp)
        previous_source = self.active[-1].source_timestamp if self.active else (self.history[-1].source_timestamp if self.history else None)
        event = None
        if previous_source is not None and source_timestamp is not None:
            delta = source_timestamp - previous_source
            if delta < 0:
                return None
            if delta > 2.0:
                event = self.finish(timestamp)
                self.history.clear()
                self.reference = None
                self.arrival_source_at = None
        current = self._luma(rgb)
        self.history.append(MotionFrame(timestamp, rgb, source_timestamp))
        if self.reference is None:
            self.reference = current
            return event
        changed = sum(abs(value - reference) >= 28 for value, reference in zip(current, self.reference))
        fraction = changed / len(current)
        luma_shift = abs(sum(current) - sum(self.reference)) / len(current)
        moving = fraction >= 0.025 and not (fraction > 0.75 and luma_shift > 25)
        if moving:
            if self.active is None and self.motion_frames == 0:
                self.arrival_at = timestamp
                self.active_started_at = timestamp
                self.arrival_source_at = source_timestamp
            self.motion_frames += 1
            self.still_frames = 0
            if self.active is not None:
                if len(self.active) >= self.max_candidate_frames:
                    event = MotionEvent(
                        "segment",
                        Candidate(tuple(self.active), self.peak_motion, self.arrival_at, self.arrival_source_at),
                    )
                    self.active = [self.active[-1]]
                    self.arrival_at = timestamp
                    self.arrival_source_at = source_timestamp
                    self.peak_motion = fraction
                else:
                    self.peak_motion = max(self.peak_motion, fraction)
                if len(self.active) < self.max_candidate_frames:
                    self.active.append(MotionFrame(timestamp, rgb, source_timestamp))
            elif self.motion_frames >= self.min_motion_frames and timestamp - self.last_finished >= self.cooldown_seconds:
                self.active = list(self.history)
                self.peak_motion = fraction
                self.motion_frames = 0
                event = MotionEvent("start", Candidate(tuple(self.active), self.peak_motion, self.arrival_at, self.arrival_source_at))
        else:
            self.motion_frames = 0
            if self.active is not None:
                self.still_frames += 1
                if len(self.active) < self.max_candidate_frames:
                    self.active.append(MotionFrame(timestamp, rgb, source_timestamp))
                if self.still_frames >= self.quiet_frames:
                    candidate = Candidate(tuple(self.active), self.peak_motion, self.arrival_at, self.arrival_source_at)
                    self.active = None
                    self.still_frames = 0
                    self.last_finished = timestamp
                    event = MotionEvent("end", candidate)
            elif fraction < 0.015:
                self.reference = current
        return event
