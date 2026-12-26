"""Crash-safe SQLite WAL state store for DriftBridge sidecar runtime state."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from driftbridge.core.models import BaselineSnapshot, SignalObservation, utc_now
from driftbridge.core.provenance import ProvenanceRecord
from driftbridge.repair.acceptance_gate import RepairDecision


class SidecarStateStore:
    """Thread-safe SQLite WAL store persisting pending repairs, PROV-O events, baselines, and post-drift buffers."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._create_schema()

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pending_repairs (
                mapping_id TEXT PRIMARY KEY,
                decision_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS provenance_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_iri TEXT NOT NULL UNIQUE,
                entity_iri TEXT NOT NULL,
                mapping_id TEXT,
                record_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS detector_baselines (
                mapping_id TEXT PRIMARY KEY,
                snapshot_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS recent_observations (
                mapping_id TEXT PRIMARY KEY,
                observations_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]) if row else ""

    def save_pending_decision(self, mapping_id: str, decision: RepairDecision) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO pending_repairs (mapping_id, decision_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(mapping_id) DO UPDATE SET
                    decision_json = excluded.decision_json,
                    updated_at = excluded.updated_at
                """,
                (mapping_id, decision.model_dump_json(), utc_now().isoformat()),
            )
            self._conn.commit()

    def delete_pending_decision(self, mapping_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM pending_repairs WHERE mapping_id = ?", (mapping_id,))
            self._conn.commit()

    def load_pending_decisions(self) -> dict[str, RepairDecision]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT mapping_id, decision_json FROM pending_repairs ORDER BY updated_at ASC"
            ).fetchall()
        out: dict[str, RepairDecision] = {}
        for row in rows:
            out[str(row["mapping_id"])] = RepairDecision.model_validate_json(row["decision_json"])
        return out

    def append_provenance(self, record: ProvenanceRecord) -> None:
        mapping_id = record.details.get("mapping_id")
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO provenance_events
                    (activity_iri, entity_iri, mapping_id, record_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record.activity_iri,
                    record.entity_iri,
                    str(mapping_id) if mapping_id is not None else None,
                    record.model_dump_json(),
                    record.timestamp.isoformat(),
                ),
            )
            self._conn.commit()

    def load_provenance(self) -> list[ProvenanceRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT record_json FROM provenance_events ORDER BY seq ASC"
            ).fetchall()
        return [ProvenanceRecord.model_validate_json(row["record_json"]) for row in rows]

    def save_detector_baseline(self, snapshot: BaselineSnapshot) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO detector_baselines (mapping_id, snapshot_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(mapping_id) DO UPDATE SET
                    snapshot_json = excluded.snapshot_json,
                    updated_at = excluded.updated_at
                """,
                (snapshot.mapping_id, snapshot.model_dump_json(), utc_now().isoformat()),
            )
            self._conn.commit()

    def load_detector_baselines(self) -> dict[str, BaselineSnapshot]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT mapping_id, snapshot_json FROM detector_baselines"
            ).fetchall()
        return {
            str(row["mapping_id"]): BaselineSnapshot.model_validate_json(row["snapshot_json"])
            for row in rows
        }

    def save_recent_observations(
        self,
        mapping_id: str,
        observations: list[SignalObservation],
    ) -> None:
        payload = json.dumps([obs.model_dump(mode="json") for obs in observations])
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO recent_observations (mapping_id, observations_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(mapping_id) DO UPDATE SET
                    observations_json = excluded.observations_json,
                    updated_at = excluded.updated_at
                """,
                (mapping_id, payload, utc_now().isoformat()),
            )
            self._conn.commit()

    def load_recent_observations(self) -> dict[str, list[SignalObservation]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT mapping_id, observations_json FROM recent_observations"
            ).fetchall()
        out: dict[str, list[SignalObservation]] = {}
        for row in rows:
            raw_list = json.loads(row["observations_json"])
            out[str(row["mapping_id"])] = [
                SignalObservation.model_validate(item) for item in raw_list
            ]
        return out

    def close(self) -> None:
        with self._lock:
            self._conn.close()
