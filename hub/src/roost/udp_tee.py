import queue
import socket
import threading
import time

from .udp_util import bind_udp_socket


class UdpTee:
    def __init__(self, listen_port: int, forward_port: int, preview_port=None, timestamp_callback=None, motion_port=None) -> None:
        self.listen_port = listen_port
        self.forward_port = forward_port
        self.preview_port = preview_port
        self.motion_port = motion_port
        self.timestamp_callback = timestamp_callback
        self.first_timestamps: queue.Queue = queue.Queue(maxsize=1)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.settimeout(0.2)
        bind_udp_socket(self.socket, listen_port)
        self.forward_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.clock_offsets = None
        self.last_latency_report = 0.0
        self.last_stats_report = 0.0
        self.running = False
        self.last_sequence = None
        self.last_timestamp = None
        self.last_ssrc = None
        self.source_packets = 0
        self.source_gaps = 0
        self.max_gap = 0
        self.out_of_order = 0
        self.backward_timestamps = 0
        self.frame_timestamps = set()
        self.repeated_frame_timestamps = 0
        self.forward_max_us = 0
        self.thread = threading.Thread(target=self.loop, name="roost-camera-ingest", daemon=True)

    @property
    def timestamp_callback(self):
        return self._timestamp_callback

    @timestamp_callback.setter
    def timestamp_callback(self, callback) -> None:
        self._timestamp_callback = callback

    def start(self) -> None:
        if not self.running:
            self.running = True
            self.thread.start()

    def loop(self) -> None:
        while self.running:
            try:
                packet, _ = self.socket.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(packet) >= 20 and packet[1] & 0x7F == 26:
                self.source_packets += 1
                sequence = int.from_bytes(packet[2:4], "big")
                timestamp = int.from_bytes(packet[4:8], "big")
                ssrc = int.from_bytes(packet[8:12], "big")
                if ssrc != self.last_ssrc:
                    self.last_sequence = None
                    self.last_timestamp = None
                    self.last_ssrc = ssrc
                if self.last_sequence is not None:
                    gap = (sequence - self.last_sequence) & 0xFFFF
                    if 1 < gap < 32768:
                        self.source_gaps += gap - 1
                        self.max_gap = max(self.max_gap, gap - 1)
                    elif gap >= 32768:
                        self.out_of_order += 1
                    delta = (timestamp - self.last_timestamp + 2**31) % 2**32 - 2**31
                    if delta < 0:
                        self.backward_timestamps += 1
                self.last_sequence = sequence
                self.last_timestamp = timestamp
                if packet[13:16] == b"\x00\x00\x00":
                    if timestamp in self.frame_timestamps:
                        self.repeated_frame_timestamps += 1
                    else:
                        self.frame_timestamps.add(timestamp)
                if time.monotonic() - self.last_stats_report >= 5:
                    print(f"ingest_stats buffer={self.socket.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)} packets={self.source_packets} gaps={self.source_gaps} max_gap={self.max_gap} out_of_order={self.out_of_order} backward_timestamps={self.backward_timestamps} unique_timestamps={len(self.frame_timestamps)} repeated_timestamps={self.repeated_frame_timestamps} forward_max_us={self.forward_max_us}", flush=True)
                    self.frame_timestamps.clear()
                    self.repeated_frame_timestamps = 0
                    self.last_stats_report = time.monotonic()
            if len(packet) >= 20 and packet[1] & 0x7F == 26 and packet[13:16] == b"\x00\x00\x00":
                timestamp = int.from_bytes(packet[4:8], "big")
                if self.clock_offsets and time.monotonic() - self.last_latency_report >= 5:
                    camera_offset = self.clock_offsets.get("192.168.2.40")
                    if camera_offset is not None:
                        expected = (time.monotonic() * 1_000_000 + camera_offset) * 90000 / 1_000_000
                        delta = (timestamp - round(expected) + 2**31) % 2**32 - 2**31
                        print(f"ingest_delay_ms={-delta / 90:.1f}", flush=True)
                    self.last_latency_report = time.monotonic()
                try:
                    self.first_timestamps.put_nowait(timestamp)
                except queue.Full:
                    pass
            if self.timestamp_callback and len(packet) >= 20 and packet[1] & 0x7F == 26 and packet[13:16] == b"\x00\x00\x00":
                self.timestamp_callback(timestamp, time.monotonic_ns() // 1000)
            started_ns = time.perf_counter_ns()
            self.forward_socket.sendto(packet, ("127.0.0.1", self.forward_port))
            if self.preview_port:
                self.forward_socket.sendto(packet, ("127.0.0.1", self.preview_port))
            if self.motion_port:
                self.forward_socket.sendto(packet, ("127.0.0.1", self.motion_port))
            self.forward_max_us = max(self.forward_max_us, (time.perf_counter_ns() - started_ns) // 1000)

    def stop(self) -> None:
        self.running = False
        self.socket.close()
        self.forward_socket.close()
        if self.thread.is_alive():
            self.thread.join(timeout=1)


def main() -> None:
    tee = UdpTee(5012, 5000)
    tee.start()
    try:
        tee.thread.join()
    except KeyboardInterrupt:
        tee.stop()


if __name__ == "__main__":
    main()
