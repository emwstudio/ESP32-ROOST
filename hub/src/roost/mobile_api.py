import json
import re
import socket
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import unquote, urlsplit

from .hamster import hamster_details_from_raw
from .hamster_analysis import load_hamster_analysis_override, summarize_hamster_visits
from .storage import Storage


class LatestFrame:
    def __init__(self) -> None:
        self.condition = threading.Condition()
        self.sequence = 0
        self.source_us = 0
        self.jpeg = b""
        self.received_at = 0.0
        self.closed = False

    def publish(self, source_us: int, jpeg: bytes) -> None:
        if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError("Expected a complete JPEG frame")
        with self.condition:
            if self.closed:
                return
            self.sequence += 1
            self.source_us = int(source_us)
            self.jpeg = jpeg
            self.received_at = time.monotonic()
            self.condition.notify_all()

    def wait_for_frame(self, after_sequence: int, timeout: float = 10.0) -> Optional[Tuple[int, int, bytes]]:
        deadline = time.monotonic() + timeout
        with self.condition:
            while self.sequence <= after_sequence and not self.closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self.condition.wait(remaining)
            if self.sequence <= after_sequence:
                return None
            return self.sequence, self.source_us, self.jpeg

    def health(self) -> Dict:
        with self.condition:
            age = max(0.0, time.monotonic() - self.received_at) if self.received_at else None
            return {"sequence": self.sequence, "last_frame_age_seconds": age, "closed": self.closed}

    def close(self) -> None:
        with self.condition:
            self.closed = True
            self.condition.notify_all()


def _model_evidence(raw_json: str) -> str:
    try:
        raw = json.loads(raw_json)
    except (TypeError, json.JSONDecodeError):
        return ""
    if isinstance(raw, dict):
        segments = raw.get("segments")
        if isinstance(segments, list):
            evidence = []
            for segment in segments:
                if not isinstance(segment, dict):
                    continue
                if isinstance(segment.get("evidence"), str) and segment["evidence"].strip():
                    evidence.append(segment["evidence"].strip())
                birds = segment.get("birds")
                if isinstance(birds, list):
                    for bird in birds:
                        if isinstance(bird, dict) and isinstance(bird.get("evidence"), str) and bird["evidence"].strip():
                            evidence.append(bird["evidence"].strip())
            return "\n".join(dict.fromkeys(evidence))
        structured = raw.get("structured")
        if isinstance(structured, dict):
            evidence = structured.get("evidence")
            return evidence.strip() if isinstance(evidence, str) else ""
        evidence = raw.get("evidence")
        return evidence.strip() if isinstance(evidence, str) else ""
    return ""


class MobileAPIServer:
    def __init__(self, database: Path, record_dir: Path, frame_source: LatestFrame, host: str = "0.0.0.0", port: int = 8765, scene: str = "balcony") -> None:
        if scene not in {"balcony", "cage", "hamster"}:
            raise ValueError("Scene must be balcony, cage or hamster")
        self.scene = scene
        self.database = Path(database)
        self.record_dir = Path(record_dir).resolve()
        self.frame_source = frame_source
        self.host = host
        self.port = port
        self.httpd = None
        self.thread = None
        self.connections = set()
        self.connections_lock = threading.Lock()
        self.stopping = False

    def start(self) -> int:
        if self.thread and self.thread.is_alive():
            return self.httpd.server_port
        api = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def setup(self):
                super().setup()
                self.connection.settimeout(10)
                api.register_connection(self.connection)

            def finish(self):
                try:
                    super().finish()
                except OSError:
                    pass
                finally:
                    api.unregister_connection(self.connection)

            def do_HEAD(self):
                api._handle(self, body=False)

            def do_GET(self):
                try:
                    api._handle(self, body=True)
                except Exception as exc:
                    print(f"Mobile API request failed: {type(exc).__name__}: {exc}", flush=True)
                    raise

        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.httpd.daemon_threads = True
        self.httpd.block_on_close = False
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="roost-mobile-api", daemon=True)
        self.thread.start()
        self.port = self.httpd.server_port
        return self.port

    def register_connection(self, connection: socket.socket) -> None:
        with self.connections_lock:
            if self.stopping:
                connection.shutdown(socket.SHUT_RDWR)
                connection.close()
            else:
                self.connections.add(connection)

    def unregister_connection(self, connection: socket.socket) -> None:
        with self.connections_lock:
            self.connections.discard(connection)

    def stop(self) -> None:
        self.stopping = True
        self.frame_source.close()
        with self.connections_lock:
            connections = list(self.connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        if self.thread and self.thread.is_alive():
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join(timeout=3)

    def _handle(self, request: BaseHTTPRequestHandler, body: bool) -> None:
        path = urlsplit(request.path).path
        if path == "/api/v0.2/health":
            self._json(request, {"ok": True, "version": "0.2.0", "scene": self.scene, "stream": self.frame_source.health()})
        elif path == "/api/v0.2/snapshot":
            self._json(request, self._snapshot())
        elif path == "/api/v0.2/live.mjpeg" and body:
            self._mjpeg(request)
        elif path.startswith("/api/v0.2/recordings/"):
            self._recording(request, body)
        else:
            request.send_error(404)

    def _json(self, request: BaseHTTPRequestHandler, payload: Dict) -> None:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request.send_response(200)
        request.send_header("Content-Type", "application/json; charset=utf-8")
        request.send_header("Content-Length", str(len(data)))
        request.send_header("Connection", "close")
        request.end_headers()
        if request.command != "HEAD":
            request.wfile.write(data)

    def _snapshot(self) -> Dict:
        with sqlite3.connect(f"file:{self.database.resolve()}?mode=ro", uri=True) as connection:
            connection.row_factory = sqlite3.Row
            visits = [dict(row) for row in connection.execute(
                """SELECT v.*, m.model, m.latency_seconds, m.raw_json FROM visits v
                   LEFT JOIN model_calls m ON m.id = (
                       SELECT MAX(mc.id) FROM model_calls mc WHERE mc.visit_id = v.id
                   ) WHERE v.scene = ? ORDER BY v.ended_at DESC""",
                (self.scene,),
            )]
            summaries = [dict(row) for row in connection.execute(
                "SELECT id, summary_date, content, model, created_at FROM daily_summaries WHERE scene = ? ORDER BY id DESC",
                (self.scene,),
            )]
            stats = dict(connection.execute(
                "SELECT COUNT(*) AS visit_count, COUNT(DISTINCT species_zh) AS candidate_species_count, "
                "COALESCE(SUM(duration_seconds), 0) AS total_duration_seconds FROM visits WHERE scene = ?",
                (self.scene,),
            ).fetchone())
            behavior_counts = dict(connection.execute("SELECT behavior, COUNT(*) FROM visits WHERE scene = ? GROUP BY behavior", (self.scene,)).fetchall())
            species_counts = dict(connection.execute(
                "SELECT species_zh, COUNT(*) FROM visits WHERE scene = ? AND species_zh IS NOT NULL AND species_zh != '' GROUP BY species_zh",
                (self.scene,),
            ).fetchall())
        subjects_by_event = {}
        cage = {"cage_subjects": [], "achievements": [], "cage_today": []}
        if self.scene == "cage":
            storage = Storage.readonly(self.database)
            try:
                cage = storage.cage_snapshot()
                with storage.lock:
                    rows = storage.connection.execute(
                        """SELECT DISTINCT o.event_id, o.subject_id, s.display_name, o.behavior
                           FROM bird_observations o JOIN subjects s ON s.id = o.subject_id
                           WHERE o.behavior IN ('drinking', 'eating') AND o.clip_path IS NOT NULL
                           ORDER BY o.subject_id, o.behavior"""
                    ).fetchall()
                for event_id, subject_id, display_name, behavior in rows:
                    subjects = subjects_by_event.setdefault(event_id, {"subject_ids": [], "subject_names": [], "subject_behaviors": []})
                    if subject_id not in subjects["subject_ids"]:
                        subjects["subject_ids"].append(subject_id)
                        subjects["subject_names"].append(display_name)
                        subjects["subject_behaviors"].append({"subject_id": subject_id, "display_name": display_name, "behaviors": []})
                    index = subjects["subject_ids"].index(subject_id)
                    subjects["subject_behaviors"][index]["behaviors"].append(behavior)
            finally:
                storage.close()
        for visit in visits:
            raw_json = visit.pop("raw_json", "")
            if self.scene == "hamster":
                details = hamster_details_from_raw(raw_json)
                visit["evidence"] = details.get("evidence", "")
                visit["location"] = details.get("location")
                visit["observations"] = details.get("observations", [])
                visit["activity"] = details.get("activity")
                visit["uncertainty"] = details.get("uncertainty") or None
            else:
                visit["evidence"] = _model_evidence(raw_json)
            available = self._recording_path(visit["id"]) is not None
            visit["recording_url"] = f"/api/v0.2/recordings/{visit['id']}.mp4" if available else None
            empty_subjects = {"subject_ids": None, "subject_names": None, "subject_behaviors": None} if self.scene != "cage" else {"subject_ids": [], "subject_names": [], "subject_behaviors": []}
            visit.update(subjects_by_event.get(visit["id"], empty_subjects))
        payload = {
            "scene": self.scene,
            "visits": visits,
            "summaries": summaries,
            "stats": {**stats, "behavior_counts": behavior_counts, "species_counts": species_counts},
            **cage,
        }
        if self.scene == "hamster":
            payload["hamster_analysis"] = load_hamster_analysis_override(self.record_dir.parent) or summarize_hamster_visits(visits)
        return payload

    def _recording_path(self, visit_id: str) -> Optional[Path]:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", visit_id):
            return None
        with sqlite3.connect(f"file:{self.database.resolve()}?mode=ro", uri=True) as connection:
            row = connection.execute("SELECT clip_path FROM visits WHERE id = ? AND scene = ?", (visit_id, self.scene)).fetchone()
        if not row:
            return None
        relative = Path(row[0])
        candidates = [relative] if relative.is_absolute() else [self.record_dir / relative, self.record_dir.parent / relative]
        for candidate in candidates:
            try:
                candidate = candidate.resolve()
                candidate.relative_to(self.record_dir)
            except (ValueError, OSError):
                continue
            if candidate.is_file() and candidate.suffix.lower() == ".mp4":
                return candidate
        return None

    def _recording(self, request: BaseHTTPRequestHandler, body: bool) -> None:
        name = unquote(urlsplit(request.path).path.rsplit("/", 1)[-1])
        visit_id = name[:-4] if name.endswith(".mp4") else name
        path = self._recording_path(visit_id)
        if path is None:
            request.send_error(404)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        partial = False
        range_header = request.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
            if not match:
                request.send_response(416)
                request.send_header("Content-Range", f"bytes */{size}")
                request.end_headers()
                return
            start = int(match.group(1))
            if match.group(2):
                end = min(int(match.group(2)), size - 1)
            if start >= size or end < start:
                request.send_response(416)
                request.send_header("Content-Range", f"bytes */{size}")
                request.end_headers()
                return
            partial = True
        length = max(0, end - start + 1)
        request.send_response(206 if partial else 200)
        request.send_header("Content-Type", "video/mp4")
        request.send_header("Accept-Ranges", "bytes")
        request.send_header("Content-Length", str(length))
        request.send_header("Connection", "close")
        if partial:
            request.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        request.end_headers()
        if body and length:
            with path.open("rb") as source:
                source.seek(start)
                request.wfile.write(source.read(length))

    def _mjpeg(self, request: BaseHTTPRequestHandler) -> None:
        request.send_response(200)
        request.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        request.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        request.send_header("Connection", "close")
        request.end_headers()
        sequence = 0
        try:
            while True:
                frame = self.frame_source.wait_for_frame(sequence, timeout=10)
                if frame is None:
                    break
                sequence, source_us, jpeg = frame
                request.wfile.write(
                    f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n"
                    f"X-Frame-Source-Us: {source_us}\r\n\r\n".encode("ascii")
                )
                request.wfile.write(jpeg)
                request.wfile.write(b"\r\n")
                request.wfile.flush()
        except OSError:
            pass
