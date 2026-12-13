import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .behavior import BehaviorObservation


class Storage:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.RLock()
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS visits (
                id TEXT PRIMARY KEY,
                clip_path TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                duration_seconds REAL NOT NULL,
                species_zh TEXT,
                species_latin TEXT,
                behavior TEXT NOT NULL,
                uncertainty TEXT,
                estimated_food_g REAL,
                food_amount_level TEXT,
                estimate_basis TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                visit_id TEXT NOT NULL,
                model TEXT NOT NULL,
                latency_seconds REAL NOT NULL,
                usage_json TEXT,
                raw_json TEXT NOT NULL,
                FOREIGN KEY (visit_id) REFERENCES visits(id)
            );
            CREATE TABLE IF NOT EXISTS daily_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                summary_date TEXT NOT NULL,
                content TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self.connection.commit()

    def record_visit(
        self,
        visit_id: str,
        clip_path: Path,
        started_at: str,
        ended_at: str,
        duration_seconds: float,
        observation: BehaviorObservation,
    ) -> None:
        status = "needs_review" if observation.uncertainty else "analyzed"
        try:
            stored_path = clip_path.resolve().relative_to(self.path.parent.resolve())
        except ValueError:
            stored_path = clip_path
        with self.lock, self.connection:
            self.connection.execute(
                """
                INSERT INTO visits (
                    id, clip_path, started_at, ended_at, duration_seconds,
                    species_zh, species_latin, behavior, uncertainty,
                    estimated_food_g, food_amount_level, estimate_basis, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    visit_id,
                    str(stored_path),
                    started_at,
                    ended_at,
                    duration_seconds,
                    observation.species_zh,
                    observation.species_latin,
                    observation.behavior.value,
                    observation.uncertainty,
                    observation.estimated_food_g,
                    observation.food_amount_level.value,
                    observation.estimate_basis,
                    status,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            self.connection.execute(
                "INSERT INTO model_calls (visit_id, model, latency_seconds, usage_json, raw_json) VALUES (?, ?, ?, ?, ?)",
                (
                    visit_id,
                    observation.model,
                    observation.latency_seconds,
                    json.dumps(observation.usage, ensure_ascii=False),
                    json.dumps(observation.raw_response, ensure_ascii=False),
                ),
            )

    def record_summary(self, summary_date: str, content: str, model: str) -> None:
        with self.lock, self.connection:
            self.connection.execute(
                "INSERT INTO daily_summaries (summary_date, content, model, created_at) VALUES (?, ?, ?, ?)",
                (summary_date, content, model, datetime.now(timezone.utc).isoformat()),
            )

    def visits(self) -> list:
        columns = [
            "id", "clip_path", "started_at", "ended_at", "duration_seconds",
            "species_zh", "species_latin", "behavior", "uncertainty",
            "estimated_food_g", "food_amount_level", "estimate_basis", "status",
        ]
        with self.lock:
            rows = self.connection.execute(
                f"SELECT {', '.join(columns)} FROM visits ORDER BY ended_at"
            ).fetchall()
        return [dict(zip(columns, row)) for row in rows]

    def close(self) -> None:
        with self.lock:
            self.connection.close()
