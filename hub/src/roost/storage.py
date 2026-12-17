import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .behavior import Behavior, BehaviorObservation
from .cage import SpeciesConfidence


ACHIEVEMENT_THRESHOLDS = (1, 10, 50, 100, 500)
CAGE_BEHAVIORS = (Behavior.DRINKING.value, Behavior.EATING.value)
CONFIDENCE_RANK = {
    SpeciesConfidence.UNKNOWN.value: 0,
    SpeciesConfidence.LOW.value: 1,
    SpeciesConfidence.MEDIUM.value: 2,
    SpeciesConfidence.HIGH.value: 3,
}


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
                created_at TEXT NOT NULL,
                scene TEXT NOT NULL DEFAULT 'balcony'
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
                created_at TEXT NOT NULL,
                scene TEXT NOT NULL DEFAULT 'balcony'
            );
            CREATE TABLE IF NOT EXISTS subjects (
                id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                color TEXT NOT NULL,
                species_zh TEXT,
                species_latin TEXT,
                species_confidence TEXT NOT NULL DEFAULT 'unknown',
                species_evidence TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS bird_observations (
                event_id TEXT NOT NULL,
                subject_id TEXT NOT NULL,
                behavior TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                species_zh TEXT,
                species_latin TEXT,
                confidence TEXT NOT NULL,
                evidence TEXT NOT NULL,
                uncertainty TEXT NOT NULL,
                clip_path TEXT,
                PRIMARY KEY (event_id, subject_id, behavior),
                FOREIGN KEY (subject_id) REFERENCES subjects(id)
            );
            CREATE INDEX IF NOT EXISTS bird_observations_subject_behavior
            ON bird_observations(subject_id, behavior, started_at);
            CREATE TABLE IF NOT EXISTS achievements (
                id TEXT PRIMARY KEY,
                subject_id TEXT NOT NULL,
                behavior TEXT NOT NULL,
                threshold INTEGER NOT NULL,
                unlocked_at TEXT NOT NULL,
                source_event_id TEXT NOT NULL,
                UNIQUE (subject_id, behavior, threshold),
                FOREIGN KEY (subject_id) REFERENCES subjects(id)
            );
            """
        )
        for table in ("visits", "daily_summaries"):
            columns = {row[1] for row in self.connection.execute(f"PRAGMA table_info({table})")}
            if "scene" not in columns:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN scene TEXT NOT NULL DEFAULT 'balcony'")
        self.connection.executemany(
            "INSERT OR IGNORE INTO subjects (id, display_name, color) VALUES (?, ?, ?)",
            [("xiaobai", "小白", "white"), ("xiaohei", "小黑", "black")],
        )
        self.connection.commit()

    @classmethod
    def readonly(cls, path: Path):
        instance = cls.__new__(cls)
        instance.path = Path(path)
        instance.connection = sqlite3.connect(
            instance.path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False,
        )
        instance.lock = threading.RLock()
        instance.connection.execute("PRAGMA query_only = ON")
        return instance

    def record_visit(
        self,
        visit_id: str,
        clip_path: Path,
        started_at: str,
        ended_at: str,
        duration_seconds: float,
        observation: BehaviorObservation,
        *,
        scene: str = "balcony",
        cage_event_id: Optional[str] = None,
    ) -> None:
        if scene not in {"balcony", "cage", "hamster"}:
            raise ValueError("Unknown observation scene")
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
                    estimated_food_g, food_amount_level, estimate_basis, status, created_at, scene
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    scene,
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
            if cage_event_id is not None:
                self._attach_cage_recording(cage_event_id, str(stored_path))

    def record_cage_observations(self, event_id, observation, started_at, ended_at) -> list:
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError("Cage observation requires an event ID")
        unlocked = []
        with self.lock, self.connection:
            for bird in observation.birds:
                subject_id = bird.subject_id
                if not bird.visible or not bird.evidence or subject_id not in {"xiaobai", "xiaohei"}:
                    continue
                if bird.species_zh:
                    current = self.connection.execute(
                        "SELECT species_zh, species_confidence FROM subjects WHERE id = ?", (subject_id,)
                    ).fetchone()
                    if not current[0] or CONFIDENCE_RANK[bird.confidence.value] >= CONFIDENCE_RANK[current[1]]:
                        self.connection.execute(
                            "UPDATE subjects SET species_zh = ?, species_latin = ?, species_confidence = ?, species_evidence = ?, updated_at = ? WHERE id = ?",
                            (bird.species_zh, bird.species_latin, bird.confidence.value, bird.evidence, datetime.now(timezone.utc).isoformat(), subject_id),
                        )
                behaviors = ["presence"]
                if bird.actionable:
                    behaviors.append(bird.behavior.value)
                elif bird.behavior not in {Behavior.DRINKING, Behavior.EATING, Behavior.UNKNOWN}:
                    behaviors.append(bird.behavior.value)
                for behavior in behaviors:
                    insert_mode = "OR IGNORE" if behavior in CAGE_BEHAVIORS else ""
                    update_clause = "" if behavior in CAGE_BEHAVIORS else """ON CONFLICT(event_id, subject_id, behavior) DO UPDATE SET
                        started_at = excluded.started_at, ended_at = excluded.ended_at,
                        species_zh = excluded.species_zh, species_latin = excluded.species_latin,
                        confidence = excluded.confidence, evidence = excluded.evidence,
                        uncertainty = excluded.uncertainty"""
                    cursor = self.connection.execute(
                        f"""INSERT {insert_mode} INTO bird_observations (
                            event_id, subject_id, behavior, started_at, ended_at,
                            species_zh, species_latin, confidence, evidence, uncertainty
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) {update_clause}""",
                        (
                            event_id, subject_id, behavior, started_at, ended_at,
                            bird.species_zh, bird.species_latin, bird.confidence.value,
                            bird.evidence, bird.uncertainty,
                        ),
                    )
                    if behavior not in CAGE_BEHAVIORS or cursor.rowcount != 1:
                        continue
                    count = self.connection.execute(
                        "SELECT COUNT(*) FROM bird_observations WHERE subject_id = ? AND behavior = ?",
                        (subject_id, behavior),
                    ).fetchone()[0]
                    for threshold in ACHIEVEMENT_THRESHOLDS:
                        if count < threshold:
                            continue
                        unlocked_at = datetime.now(timezone.utc).isoformat()
                        achievement_id = f"{subject_id}-{behavior}-{threshold}"
                        inserted = self.connection.execute(
                            "INSERT OR IGNORE INTO achievements (id, subject_id, behavior, threshold, unlocked_at, source_event_id) VALUES (?, ?, ?, ?, ?, ?)",
                            (achievement_id, subject_id, behavior, threshold, unlocked_at, event_id),
                        )
                        if inserted.rowcount == 1:
                            unlocked.append({
                                "id": achievement_id, "subject_id": subject_id,
                                "behavior": behavior, "threshold": threshold,
                                "unlocked_at": unlocked_at, "source_event_id": event_id,
                            })
        return unlocked

    def attach_cage_recording(self, event_id, clip_path: Path) -> int:
        try:
            stored_path = clip_path.resolve().relative_to(self.path.parent.resolve())
        except ValueError:
            stored_path = clip_path
        with self.lock, self.connection:
            return self._attach_cage_recording(event_id, str(stored_path))

    def _attach_cage_recording(self, event_id, stored_path: str) -> int:
        cursor = self.connection.execute(
            "UPDATE bird_observations SET clip_path = ? WHERE event_id = ? AND behavior IN (?, ?)",
            (stored_path, event_id, *CAGE_BEHAVIORS),
        )
        return cursor.rowcount

    def _cage_counts(self, today: bool) -> Dict[str, Dict[str, int]]:
        result = {
            subject_id: {behavior: 0 for behavior in CAGE_BEHAVIORS}
            for subject_id in ("xiaobai", "xiaohei")
        }
        date_filter = "AND date(started_at, 'localtime') = date('now', 'localtime')" if today else ""
        rows = self.connection.execute(
            f"SELECT subject_id, behavior, COUNT(*) FROM bird_observations "
            f"WHERE behavior IN (?, ?) {date_filter} GROUP BY subject_id, behavior",
            CAGE_BEHAVIORS,
        ).fetchall()
        for subject_id, behavior, count in rows:
            result[subject_id][behavior] = count
        return result

    def cage_snapshot(self) -> Dict[str, Any]:
        with self.lock:
            subject_rows = self.connection.execute(
                "SELECT * FROM subjects ORDER BY CASE id WHEN 'xiaobai' THEN 0 ELSE 1 END"
            ).fetchall()
            columns = [description[0] for description in self.connection.execute("SELECT * FROM subjects LIMIT 0").description]
            today = self._cage_counts(today=True)
            totals = self._cage_counts(today=False)
            subjects = []
            for row in subject_rows:
                subject = dict(zip(columns, row))
                seen_at = self.connection.execute(
                    "SELECT MAX(started_at) FROM bird_observations WHERE subject_id = ?",
                    (subject["id"],),
                ).fetchone()[0]
                latest = self.connection.execute(
                    """SELECT behavior, evidence, uncertainty FROM bird_observations
                       WHERE subject_id = ? AND started_at = (
                           SELECT MAX(started_at) FROM bird_observations WHERE subject_id = ?
                       )""",
                    (subject["id"], subject["id"]),
                ).fetchall()
                behaviors = sorted({row[0] for row in latest if row[0] != "presence"})
                subject.update({
                    "last_seen_at": seen_at,
                    "last_behavior": ",".join(behaviors) if behaviors else None,
                    "last_evidence": "\n".join(dict.fromkeys(row[1] for row in latest if row[1])),
                    "last_uncertainty": "\n".join(dict.fromkeys(row[2] for row in latest if row[2])),
                    "today_counts": today[subject["id"]],
                    "total_counts": totals[subject["id"]],
                })
                subjects.append(subject)
            unlocked_rows = self.connection.execute(
                "SELECT subject_id, behavior, threshold, unlocked_at, source_event_id FROM achievements"
            ).fetchall()
            unlocked = {(row[0], row[1], row[2]): row for row in unlocked_rows}
            achievements = []
            for subject in subjects:
                for behavior in CAGE_BEHAVIORS:
                    for threshold in ACHIEVEMENT_THRESHOLDS:
                        key = (subject["id"], behavior, threshold)
                        row = unlocked.get(key)
                        achievements.append({
                            "id": f"{subject['id']}-{behavior}-{threshold}",
                            "subject_id": subject["id"], "behavior": behavior,
                            "threshold": threshold, "count": totals[subject["id"]][behavior],
                            "unlocked_at": row[3] if row else None,
                            "source_event_id": row[4] if row else None,
                        })
            hours = {subject_id: {hour: 0 for hour in range(24)} for subject_id in totals}
            rows = self.connection.execute(
                """SELECT subject_id, CAST(strftime('%H', started_at, 'localtime') AS INTEGER), COUNT(*)
                   FROM bird_observations WHERE behavior IN (?, ?)
                   AND date(started_at, 'localtime') = date('now', 'localtime')
                   GROUP BY subject_id, 2""",
                CAGE_BEHAVIORS,
            ).fetchall()
            for subject_id, hour, count in rows:
                hours[subject_id][hour] = count
            cage_today = [{
                "subject_id": subject["id"],
                "drinking": today[subject["id"]][Behavior.DRINKING.value],
                "eating": today[subject["id"]][Behavior.EATING.value],
                "hours": [{"hour": hour, "count": hours[subject["id"]][hour]} for hour in range(24)],
            } for subject in subjects]
            return {"cage_subjects": subjects, "achievements": achievements, "cage_today": cage_today}

    def cage_behavior_records(self) -> list:
        with self.lock:
            rows = self.connection.execute(
                """SELECT o.event_id, o.subject_id, s.display_name, o.behavior,
                   o.started_at, o.ended_at, o.evidence, o.uncertainty, o.clip_path
                   FROM bird_observations o JOIN subjects s ON s.id = o.subject_id
                   WHERE o.behavior IN (?, ?) AND date(o.started_at, 'localtime') = date('now', 'localtime')
                   ORDER BY o.started_at DESC LIMIT 200""",
                CAGE_BEHAVIORS,
            ).fetchall()
        columns = ["event_id", "subject_id", "display_name", "behavior", "started_at", "ended_at", "evidence", "uncertainty", "clip_path"]
        return [dict(zip(columns, row)) for row in rows]

    def record_summary(self, summary_date: str, content: str, model: str, *, scene: str = "balcony") -> None:
        if scene not in {"balcony", "cage", "hamster"}:
            raise ValueError("Unknown observation scene")
        with self.lock, self.connection:
            self.connection.execute(
                "INSERT INTO daily_summaries (summary_date, content, model, created_at, scene) VALUES (?, ?, ?, ?, ?)",
                (summary_date, content, model, datetime.now(timezone.utc).isoformat(), scene),
            )

    def visits(self, *, scene: Optional[str] = None) -> list:
        columns = [
            "id", "clip_path", "started_at", "ended_at", "duration_seconds",
            "species_zh", "species_latin", "behavior", "uncertainty",
            "estimated_food_g", "food_amount_level", "estimate_basis", "status", "scene",
        ]
        with self.lock:
            if scene is None:
                rows = self.connection.execute(
                    f"SELECT {', '.join(columns)} FROM visits ORDER BY ended_at"
                ).fetchall()
            else:
                rows = self.connection.execute(
                    f"SELECT {', '.join(columns)} FROM visits WHERE scene = ? ORDER BY ended_at", (scene,)
                ).fetchall()
        return [dict(zip(columns, row)) for row in rows]

    def close(self) -> None:
        with self.lock:
            self.connection.close()
