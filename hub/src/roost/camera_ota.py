import argparse
import hashlib
import http.server
import json
import secrets
import socket
import threading
import time
from pathlib import Path

CONTROL_PORT = 5008
MAX_IMAGE_SIZE = 3 * 1024 * 1024


def local_ip_for(camera_ip):
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect((camera_ip, CONTROL_PORT))
        return probe.getsockname()[0]
    finally:
        probe.close()


def request_id():
    return secrets.randbits(31) or 1


class FirmwareServer:
    def __init__(self, hub_ip, firmware):
        self.data = bytes(firmware) if isinstance(firmware, (bytes, bytearray)) else Path(firmware).read_bytes()
        self.path = f"/ota/{secrets.token_urlsafe(18)}.bin"

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                if handler.path != self.path:
                    handler.send_error(404)
                    return
                try:
                    handler.send_response(200)
                    handler.send_header("Content-Type", "application/octet-stream")
                    handler.send_header("Content-Length", str(len(self.data)))
                    handler.end_headers()
                    handler.wfile.write(self.data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(handler, format, *args):
                return

        self.httpd = http.server.ThreadingHTTPServer((hub_ip, 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://{hub_ip}:{self.httpd.server_address[1]}{self.path}"
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="roost-ota-http", daemon=True)
        self.thread.start()

    def close(self):
        if self.thread:
            self.httpd.shutdown()
            self.thread.join(timeout=3)
        self.httpd.server_close()


class CameraOTAClient:
    def __init__(self, camera_ip, hub_ip, *, camera_port=CONTROL_PORT, timeout=240):
        self.camera_ip = camera_ip
        self.camera_port = camera_port
        self.hub_ip = hub_ip
        self.timeout = timeout
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((hub_ip, 0))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.socket.close()

    def send(self, message):
        self.socket.sendto(json.dumps(message).encode(), (self.camera_ip, self.camera_port))

    def wait_response(self, expected_type, expected_id, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.socket.settimeout(max(0.01, deadline - time.monotonic()))
            try:
                data, address = self.socket.recvfrom(4096)
            except socket.timeout:
                return None
            if address[0] != self.camera_ip:
                continue
            try:
                message = json.loads(data)
            except (ValueError, UnicodeDecodeError):
                continue
            if message.get("type") == expected_type and message.get("request_id") == expected_id:
                return message
        return None

    def request(self, message, expected_type, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.send(message)
            response = self.wait_response(expected_type, message["request_id"], min(1, max(0.01, deadline - time.monotonic())))
            if response:
                return response
        raise TimeoutError(f"Camera did not answer {message['type']}")

    def info(self, timeout=5):
        return self.request({"type": "camera_ota_info", "request_id": request_id()}, "camera_ota_info", timeout)

    def perform_update(self, size, url):
        update_id = request_id()
        message = {
            "type": "camera_ota_begin",
            "request_id": update_id,
            "url": url,
            "size": size,
        }
        deadline = time.monotonic() + self.timeout
        attempts = 0
        acknowledged = False
        next_attempt = 0
        last_progress = None
        while time.monotonic() < deadline:
            now = time.monotonic()
            if not acknowledged and attempts < 3 and now >= next_attempt:
                self.send(message)
                attempts += 1
                next_attempt = now + 1
            response = self.wait_response("camera_ota_status", update_id, min(0.5, max(0.01, deadline - now)))
            if not response:
                if not acknowledged and attempts >= 3 and time.monotonic() >= next_attempt:
                    raise TimeoutError("Camera did not start OTA")
                continue
            stage = response.get("stage")
            if stage == "error" or response.get("error"):
                raise RuntimeError(f"Camera OTA failed: {response.get('error') or stage}")
            acknowledged = True
            progress = (response.get("received"), response.get("total"), stage)
            if progress != last_progress:
                print(json.dumps({"stage": stage, "received": progress[0], "total": progress[1]}), flush=True)
                last_progress = progress
            if stage == "rebooting":
                return True
        if acknowledged:
            return False
        raise TimeoutError("Camera OTA timed out")

    def wait_for_partition_change(self, before):
        deadline = time.monotonic() + min(90, self.timeout)
        previous = before["running_partition"]
        expected = before["next_partition"]
        while time.monotonic() < deadline:
            try:
                after = self.info(timeout=2)
                current = after.get("running_partition")
                if not current:
                    raise RuntimeError("Camera OTA info omitted running_partition")
                if current == expected:
                    return after
                if current != previous:
                    raise RuntimeError(f"Camera booted unexpected partition {current}; expected {expected}")
            except TimeoutError:
                pass
            time.sleep(0.5)
        raise TimeoutError(f"Camera did not boot expected OTA partition {expected}")

    def update(self, firmware):
        firmware = Path(firmware)
        if not firmware.is_file():
            raise ValueError("Firmware file does not exist")
        image = firmware.read_bytes()
        size = len(image)
        if size <= 0 or size > MAX_IMAGE_SIZE:
            raise ValueError("Firmware must be a nonempty application image no larger than 3 MiB")
        before = self.info(timeout=min(5, self.timeout))
        if not before.get("running_partition") or not before.get("next_partition") or before["next_partition"] == before["running_partition"]:
            raise ValueError("Camera returned invalid current/next partition information")
        digest = hashlib.sha256(image).hexdigest()
        server = FirmwareServer(self.hub_ip, image)
        server.start()
        try:
            completion_acknowledged = self.perform_update(size, server.url)
        finally:
            server.close()
        after = self.wait_for_partition_change(before)
        return {
            "before": before,
            "after": after,
            "bytes": size,
            "sha256": digest,
            "completion_acknowledged": completion_acknowledged,
        }


def main():
    parser = argparse.ArgumentParser(prog="roost-camera-ota")
    parser.add_argument("--firmware", type=Path)
    parser.add_argument("--camera-ip", default="192.168.2.40")
    parser.add_argument("--hub-ip")
    parser.add_argument("--info-only", action="store_true")
    parser.add_argument("--timeout", type=float, default=240)
    args = parser.parse_args()
    if not args.info_only and not args.firmware:
        parser.error("--firmware is required unless --info-only is used")
    hub_ip = args.hub_ip or local_ip_for(args.camera_ip)
    try:
        with CameraOTAClient(args.camera_ip, hub_ip, timeout=args.timeout) as client:
            result = client.info(timeout=args.timeout) if args.info_only else client.update(args.firmware)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, RuntimeError, TimeoutError, ValueError) as error:
        print(f"Camera OTA failed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
