import argparse
import json
import queue
import select
import socket
import time
from collections import OrderedDict
from dataclasses import replace
from typing import Callable, Dict, Optional

from .rtp_jpeg import RtpJpegReassembler, packetize_frame
from .udp_util import bind_udp_socket


def _run_frame_relay(
    listen_port: int,
    target_ip: str,
    target_port: int,
    interval_ms: float = 0.0,
    on_message: Optional[Callable[[Dict], None]] = None,
    camera_ip: Optional[str] = None,
    preview_timestamps=None,
    control_port: int = 5008,
    camera_control_port: int = 5008,
    stop_event=None,
    ready_event=None,
) -> None:
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
    bind_udp_socket(receiver, listen_port)
    control = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    control.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    bind_udp_socket(control, control_port)
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    reassembler = RtpJpegReassembler()
    interval = interval_ms / 1000
    cache = OrderedDict()
    frame_times = OrderedDict()
    pending_sync = {}
    next_sync = 0
    sync_id = 0
    sequence = 0
    ssrc = 0x524F4F53
    received = 0
    received_frames = 0
    nack_requests = 0
    retransmitted = 0
    emit_last_us = 0
    emit_max_us = 0
    send_max_us = 0
    last_error_report = 0.0

    def forward(packet: bytes) -> None:
        nonlocal last_error_report, send_max_us
        started_ns = time.perf_counter_ns()
        try:
            sender.sendto(packet, (target_ip, target_port))
            send_max_us = max(send_max_us, (time.perf_counter_ns() - started_ns) // 1000)
        except OSError as exc:
            now = time.monotonic()
            if now - last_error_report >= 5:
                print(f"Frame relay send failed: {exc}", flush=True)
                last_error_report = now

    def report(message: Dict) -> None:
        if on_message:
            try:
                on_message(message)
            except Exception as exc:
                print(f"frame relay callback failed: {type(exc).__name__}", flush=True)

    def emit(frame) -> None:
        nonlocal sequence, emit_last_us, emit_max_us
        emit_started_ns = time.perf_counter_ns()
        if preview_timestamps is not None:
            try:
                _, source_timestamp = preview_timestamps.get_nowait()
                frame = replace(frame, timestamp=source_timestamp & 0xFFFFFFFF)
            except queue.Empty:
                pass
        packets = packetize_frame(frame, ssrc, sequence)
        for packet in packets:
            packet_sequence = int.from_bytes(packet[2:4], "big")
            cache[(ssrc, packet_sequence)] = packet
            if len(cache) > 512:
                cache.popitem(last=False)
            forward(packet)
            if packet[13:16] == b"\x00\x00\x00":
                frame_times.setdefault(frame.timestamp, [frame.first_received_us, 0])
                frame_times.move_to_end(frame.timestamp)
                if len(frame_times) > 128:
                    frame_times.popitem(last=False)
            if packet[1] & 0x80:
                frame_times[frame.timestamp][1] = int(time.monotonic() * 1_000_000)
                report({
                    "type": "video_frame",
                    "rtp_timestamp": frame.timestamp,
                    "first_received_us": frame_times[frame.timestamp][0],
                    "last_forwarded_us": frame_times[frame.timestamp][1],
                })
            if interval:
                time.sleep(interval)
        sequence = (sequence + len(packets)) & 0xFFFF
        emit_last_us = (time.perf_counter_ns() - emit_started_ns) // 1000
        emit_max_us = max(emit_max_us, emit_last_us)

    if ready_event:
        ready_event.set()
    print(f"Complete-frame relay :{listen_port} -> {target_ip}:{target_port}, interval={interval_ms}ms", flush=True)
    while stop_event is None or not stop_event.is_set():
        now_us = int(time.monotonic() * 1_000_000)
        if now_us >= next_sync:
            for ip in (target_ip, camera_ip):
                if not ip:
                    continue
                sync_id += 1
                pending_sync[sync_id] = (ip, now_us)
                payload = json.dumps({"type": "time_sync", "message_id": sync_id, "hub_time_us": now_us}).encode("utf-8")
                try:
                    control.sendto(payload, (ip, camera_control_port))
                except OSError as exc:
                    if time.monotonic() - last_error_report >= 5:
                        print(f"time sync send failed: {exc}", flush=True)
                        last_error_report = time.monotonic()
            next_sync = now_us + 5_000_000
            pending_sync = {key: value for key, value in pending_sync.items() if now_us - value[1] < 2_000_000}
        readable, _, _ = select.select([receiver, control], [], [], 0.1)
        if receiver in readable:
            packet, _ = receiver.recvfrom(65535)
            received += 1
            frame = reassembler.feed(packet, now_us)
            if frame:
                received_frames += 1
                emit(frame)
        if control in readable:
            data, address = control.recvfrom(65535)
            try:
                message = json.loads(data)
            except (ValueError, UnicodeDecodeError):
                continue
            message["source_ip"] = address[0]
            if message.get("type") == "time_sync_response":
                pending = pending_sync.pop(message.get("message_id"), None)
                if pending and pending[0] == address[0]:
                    sent_us = pending[1]
                    received_us = int(time.monotonic() * 1_000_000)
                    rtt_us = received_us - sent_us
                    if 0 <= rtt_us < 500_000:
                        offset = message["board_time_us"] - (sent_us + received_us) / 2
                        report({"type": "clock_offset", "source_ip": address[0], "offset_us": offset, "rtt_us": rtt_us})
                report(message)
                continue
            report(message)
            if message.get("type") == "display_heartbeat":
                print(
                    f"display {data.decode()} received={received} frames={received_frames} "
                    f"partial={reassembler.dropped_partial} stale={reassembler.dropped_stale} invalid={reassembler.invalid_packets} "
                    f"last_drop={reassembler.drop_debug} nack_requests={nack_requests} retransmitted={retransmitted} "
                    f"emit_last_us={emit_last_us} emit_max_us={emit_max_us} send_max_us={send_max_us}",
                    flush=True,
                )
                continue
            if message.get("type") != "video_nack":
                continue
            first = int(message["first"])
            last = int(message["last"])
            ssrc_value = int(message["ssrc"])
            if last - first + 1 > 64 or ssrc_value != ssrc:
                continue
            nack_requests += 1
            for missing in range(first, last + 1):
                packet = cache.get((ssrc, missing & 0xFFFF))
                if packet:
                    forward(packet)
                    retransmitted += 1
                    if interval:
                        time.sleep(interval)
    receiver.close()
    control.close()
    sender.close()


def run_frame_relay(
    listen_port: int,
    target_ip: str,
    target_port: int,
    interval_ms: float = 0.0,
    on_message: Optional[Callable[[Dict], None]] = None,
    camera_ip: Optional[str] = None,
    preview_timestamps=None,
    control_port: int = 5008,
    camera_control_port: int = 5008,
    stop_event=None,
    ready_event=None,
    error_queue=None,
) -> None:
    try:
        _run_frame_relay(
            listen_port,
            target_ip,
            target_port,
            interval_ms,
            on_message,
            camera_ip,
            preview_timestamps,
            control_port,
            camera_control_port,
            stop_event,
            ready_event,
        )
    except Exception as exc:
        if error_queue is not None:
            error_queue.put(str(exc))
        raise
    finally:
        if ready_event:
            ready_event.set()


def main() -> None:
    parser = argparse.ArgumentParser(prog="roost-frame-relay")
    parser.add_argument("--listen-port", type=int, default=5013)
    parser.add_argument("--target-ip", required=True)
    parser.add_argument("--target-port", type=int, default=5004)
    parser.add_argument("--interval-ms", type=float, default=0.0)
    parser.add_argument("--camera-ip", default="192.168.2.40")
    args = parser.parse_args()
    run_frame_relay(args.listen_port, args.target_ip, args.target_port, args.interval_ms, camera_ip=args.camera_ip)


if __name__ == "__main__":
    main()
