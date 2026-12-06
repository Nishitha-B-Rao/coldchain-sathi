from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import get_settings
from .rag import cosine_similarity

logger = logging.getLogger("coldchain.db")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ColdChainDatabase:
    """
    Production-ready persistence engine supporting PostgreSQL 16 + pgvector (`DATABASE_URL`)
    with automatic resilient fallback to SQLite + 768d cosine similarity when Postgres is not
    attached or unreachable. Every read/write operation executes real SQL transactions.
    """

    def __init__(self) -> None:
        self.settings = get_settings()
        self.backend_mode: str = "uninitialized"
        self._sqlite_lock = threading.RLock()
        self._pg_dsn: str | None = None
        self._configure_driver()

    def _configure_driver(self) -> None:
        dsn = self.settings.database_url
        if dsn.startswith("postgres://") or dsn.startswith("postgresql://"):
            try:
                import psycopg

                with psycopg.connect(dsn, connect_timeout=3) as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1")
                self._pg_dsn = dsn
                self.backend_mode = "postgresql+pgvector"
                logger.info("Connected to PostgreSQL + pgvector database.")
                return
            except Exception as exc:
                logger.warning(
                    "PostgreSQL at DATABASE_URL unreachable (%s); activating embedded SQLite + 768d vector store at %s",
                    exc,
                    self.settings.sqlite_path,
                )
        self.backend_mode = "sqlite+vector768"

    def _pg_conn(self):
        import psycopg
        from psycopg.rows import dict_row

        assert self._pg_dsn is not None
        return psycopg.connect(self._pg_dsn, row_factory=dict_row)

    def _sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.settings.sqlite_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self) -> None:
        dim = self.settings.embedding_dimensions
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS shipments (
                            shipment_id TEXT PRIMARY KEY,
                            truck_number TEXT NOT NULL,
                            bay_location TEXT NOT NULL,
                            cargo_type TEXT NOT NULL,
                            allowed_min_c REAL NOT NULL,
                            allowed_max_c REAL NOT NULL,
                            allowed_range TEXT NOT NULL,
                            status TEXT NOT NULL,
                            carrier TEXT NOT NULL,
                            origin TEXT NOT NULL,
                            destination TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS cold_bays (
                            bay_id TEXT PRIMARY KEY,
                            temp_range TEXT NOT NULL,
                            min_temp_c REAL NOT NULL,
                            max_temp_c REAL NOT NULL,
                            status TEXT NOT NULL,
                            distance_m INTEGER NOT NULL,
                            reserved_for_shipment TEXT,
                            updated_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute(
                        f"""
                        CREATE TABLE IF NOT EXISTS sops (
                            sop_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL,
                            category TEXT NOT NULL,
                            temp_scope TEXT NOT NULL,
                            content TEXT NOT NULL,
                            embedding_model TEXT NOT NULL,
                            embedding vector({dim}) NOT NULL
                        );
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS excursion_events (
                            excursion_id TEXT PRIMARY KEY,
                            shipment_id TEXT NOT NULL REFERENCES shipments(shipment_id),
                            detected_temp_c REAL NOT NULL,
                            duration_mins INTEGER NOT NULL,
                            notes TEXT NOT NULL,
                            image_url TEXT NOT NULL,
                            gcs_uri TEXT,
                            sha256_hash TEXT NOT NULL,
                            captured_at_utc TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS response_actions (
                            action_id TEXT PRIMARY KEY,
                            shipment_id TEXT NOT NULL,
                            action_type TEXT NOT NULL,
                            summary TEXT NOT NULL,
                            confirmed_by_voice BOOLEAN NOT NULL DEFAULT TRUE,
                            metadata_json TEXT NOT NULL,
                            executed_at_utc TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS qa_escalations (
                            escalation_id TEXT PRIMARY KEY,
                            shipment_id TEXT NOT NULL,
                            excursion_id TEXT NOT NULL,
                            sop_id TEXT NOT NULL,
                            severity TEXT NOT NULL,
                            summary TEXT NOT NULL,
                            image_url TEXT NOT NULL,
                            sha256_hash TEXT NOT NULL,
                            transcript_excerpt TEXT NOT NULL,
                            status TEXT NOT NULL,
                            qa_officer_notes TEXT NOT NULL DEFAULT '',
                            created_at_utc TEXT NOT NULL,
                            updated_at_utc TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS incident_timeline (
                            seq BIGSERIAL PRIMARY KEY,
                            event_id TEXT NOT NULL,
                            shipment_id TEXT NOT NULL,
                            stage TEXT NOT NULL,
                            title TEXT NOT NULL,
                            detail TEXT NOT NULL DEFAULT '',
                            created_at_utc TEXT NOT NULL
                        );
                        """
                    )
                conn.commit()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS shipments (
                        shipment_id TEXT PRIMARY KEY,
                        truck_number TEXT NOT NULL,
                        bay_location TEXT NOT NULL,
                        cargo_type TEXT NOT NULL,
                        allowed_min_c REAL NOT NULL,
                        allowed_max_c REAL NOT NULL,
                        allowed_range TEXT NOT NULL,
                        status TEXT NOT NULL,
                        carrier TEXT NOT NULL,
                        origin TEXT NOT NULL,
                        destination TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS cold_bays (
                        bay_id TEXT PRIMARY KEY,
                        temp_range TEXT NOT NULL,
                        min_temp_c REAL NOT NULL,
                        max_temp_c REAL NOT NULL,
                        status TEXT NOT NULL,
                        distance_m INTEGER NOT NULL,
                        reserved_for_shipment TEXT,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS sops (
                        sop_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        category TEXT NOT NULL,
                        temp_scope TEXT NOT NULL,
                        content TEXT NOT NULL,
                        embedding_model TEXT NOT NULL,
                        embedding_json TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS excursion_events (
                        excursion_id TEXT PRIMARY KEY,
                        shipment_id TEXT NOT NULL,
                        detected_temp_c REAL NOT NULL,
                        duration_mins INTEGER NOT NULL,
                        notes TEXT NOT NULL,
                        image_url TEXT NOT NULL,
                        gcs_uri TEXT,
                        sha256_hash TEXT NOT NULL,
                        captured_at_utc TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS response_actions (
                        action_id TEXT PRIMARY KEY,
                        shipment_id TEXT NOT NULL,
                        action_type TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        confirmed_by_voice INTEGER NOT NULL DEFAULT 1,
                        metadata_json TEXT NOT NULL,
                        executed_at_utc TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS qa_escalations (
                        escalation_id TEXT PRIMARY KEY,
                        shipment_id TEXT NOT NULL,
                        excursion_id TEXT NOT NULL,
                        sop_id TEXT NOT NULL,
                        severity TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        image_url TEXT NOT NULL,
                        sha256_hash TEXT NOT NULL,
                        transcript_excerpt TEXT NOT NULL,
                        status TEXT NOT NULL,
                        qa_officer_notes TEXT NOT NULL DEFAULT '',
                        created_at_utc TEXT NOT NULL,
                        updated_at_utc TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS incident_timeline (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT NOT NULL,
                        shipment_id TEXT NOT NULL,
                        stage TEXT NOT NULL,
                        title TEXT NOT NULL,
                        detail TEXT NOT NULL DEFAULT '',
                        created_at_utc TEXT NOT NULL
                    );
                    """
                )
                conn.commit()

    def count_sops_and_models(self) -> tuple[int, set[str]]:
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT embedding_model, COUNT(*) AS cnt FROM sops GROUP BY embedding_model")
                    rows = cur.fetchall()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                rows = [dict(r) for r in conn.execute("SELECT embedding_model, COUNT(*) AS cnt FROM sops GROUP BY embedding_model")]
        total = sum(int(r["cnt"]) for r in rows)
        models = {str(r["embedding_model"]) for r in rows}
        return total, models

    def upsert_seed_data(
        self,
        shipments: list[dict[str, Any]],
        cold_bays: list[dict[str, Any]],
        sops_with_embeddings: list[dict[str, Any]],
        reset_operational_logs: bool = False,
    ) -> None:
        now = utc_now_iso()
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    if reset_operational_logs:
                        cur.execute("DELETE FROM incident_timeline;")
                        cur.execute("DELETE FROM qa_escalations;")
                        cur.execute("DELETE FROM response_actions;")
                        cur.execute("DELETE FROM excursion_events;")
                    for s in shipments:
                        cur.execute(
                            """
                            INSERT INTO shipments (
                                shipment_id, truck_number, bay_location, cargo_type,
                                allowed_min_c, allowed_max_c, allowed_range, status,
                                carrier, origin, destination, updated_at
                            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (shipment_id) DO UPDATE SET
                                truck_number=EXCLUDED.truck_number,
                                bay_location=EXCLUDED.bay_location,
                                cargo_type=EXCLUDED.cargo_type,
                                allowed_min_c=EXCLUDED.allowed_min_c,
                                allowed_max_c=EXCLUDED.allowed_max_c,
                                allowed_range=EXCLUDED.allowed_range,
                                status=EXCLUDED.status,
                                carrier=EXCLUDED.carrier,
                                origin=EXCLUDED.origin,
                                destination=EXCLUDED.destination,
                                updated_at=EXCLUDED.updated_at;
                            """,
                            (
                                s["shipment_id"], s["truck_number"], s["bay_location"], s["cargo_type"],
                                s["allowed_min_c"], s["allowed_max_c"], s["allowed_range"], s["status"],
                                s["carrier"], s["origin"], s["destination"], now,
                            ),
                        )
                    for b in cold_bays:
                        cur.execute(
                            """
                            INSERT INTO cold_bays (
                                bay_id, temp_range, min_temp_c, max_temp_c,
                                status, distance_m, reserved_for_shipment, updated_at
                            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (bay_id) DO UPDATE SET
                                temp_range=EXCLUDED.temp_range,
                                min_temp_c=EXCLUDED.min_temp_c,
                                max_temp_c=EXCLUDED.max_temp_c,
                                status=EXCLUDED.status,
                                distance_m=EXCLUDED.distance_m,
                                reserved_for_shipment=EXCLUDED.reserved_for_shipment,
                                updated_at=EXCLUDED.updated_at;
                            """,
                            (
                                b["bay_id"], b["temp_range"], b["min_temp_c"], b["max_temp_c"],
                                b["status"], b["distance_m"], b.get("reserved_for_shipment"), now,
                            ),
                        )
                    for sop in sops_with_embeddings:
                        vec_literal = "[" + ",".join(f"{v:.6f}" for v in sop["embedding"]) + "]"
                        cur.execute(
                            """
                            INSERT INTO sops (sop_id, title, category, temp_scope, content, embedding_model, embedding)
                            VALUES (%s,%s,%s,%s,%s,%s,%s::vector)
                            ON CONFLICT (sop_id) DO UPDATE SET
                                title=EXCLUDED.title,
                                category=EXCLUDED.category,
                                temp_scope=EXCLUDED.temp_scope,
                                content=EXCLUDED.content,
                                embedding_model=EXCLUDED.embedding_model,
                                embedding=EXCLUDED.embedding;
                            """,
                            (
                                sop["sop_id"], sop["title"], sop["category"],
                                sop["temp_scope"], sop["content"], sop["embedding_model"], vec_literal,
                            ),
                        )
                conn.commit()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                if reset_operational_logs:
                    conn.execute("DELETE FROM incident_timeline;")
                    conn.execute("DELETE FROM qa_escalations;")
                    conn.execute("DELETE FROM response_actions;")
                    conn.execute("DELETE FROM excursion_events;")
                for s in shipments:
                    conn.execute(
                        """
                        INSERT INTO shipments (
                            shipment_id, truck_number, bay_location, cargo_type,
                            allowed_min_c, allowed_max_c, allowed_range, status,
                            carrier, origin, destination, updated_at
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(shipment_id) DO UPDATE SET
                            truck_number=excluded.truck_number,
                            bay_location=excluded.bay_location,
                            cargo_type=excluded.cargo_type,
                            allowed_min_c=excluded.allowed_min_c,
                            allowed_max_c=excluded.allowed_max_c,
                            allowed_range=excluded.allowed_range,
                            status=excluded.status,
                            carrier=excluded.carrier,
                            origin=excluded.origin,
                            destination=excluded.destination,
                            updated_at=excluded.updated_at;
                        """,
                        (
                            s["shipment_id"], s["truck_number"], s["bay_location"], s["cargo_type"],
                            s["allowed_min_c"], s["allowed_max_c"], s["allowed_range"], s["status"],
                            s["carrier"], s["origin"], s["destination"], now,
                        ),
                    )
                for b in cold_bays:
                    conn.execute(
                        """
                        INSERT INTO cold_bays (
                            bay_id, temp_range, min_temp_c, max_temp_c,
                            status, distance_m, reserved_for_shipment, updated_at
                        ) VALUES (?,?,?,?,?,?,?,?)
                        ON CONFLICT(bay_id) DO UPDATE SET
                            temp_range=excluded.temp_range,
                            min_temp_c=excluded.min_temp_c,
                            max_temp_c=excluded.max_temp_c,
                            status=excluded.status,
                            distance_m=excluded.distance_m,
                            reserved_for_shipment=excluded.reserved_for_shipment,
                            updated_at=excluded.updated_at;
                        """,
                        (
                            b["bay_id"], b["temp_range"], b["min_temp_c"], b["max_temp_c"],
                            b["status"], b["distance_m"], b.get("reserved_for_shipment"), now,
                        ),
                    )
                for sop in sops_with_embeddings:
                    conn.execute(
                        """
                        INSERT INTO sops (sop_id, title, category, temp_scope, content, embedding_model, embedding_json)
                        VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(sop_id) DO UPDATE SET
                            title=excluded.title,
                            category=excluded.category,
                            temp_scope=excluded.temp_scope,
                            content=excluded.content,
                            embedding_model=excluded.embedding_model,
                            embedding_json=excluded.embedding_json;
                        """,
                        (
                            sop["sop_id"], sop["title"], sop["category"],
                            sop["temp_scope"], sop["content"], sop["embedding_model"],
                            json.dumps(sop["embedding"]),
                        ),
                    )
                conn.commit()

    def get_shipment(self, identifier: str) -> dict[str, Any] | None:
        import re

        raw = identifier.strip()
        if not raw:
            return None

        # Check if input contains an explicit Indian vehicle state/plate prefix (e.g. KA-19, DL-01) or spoken shorthand (e.g. "K19" -> KA-19)
        plate_match = re.search(r"\b([A-Za-z]{2})[-\s]?(\d{1,4})\b", raw)
        short_plate_match = re.search(r"\b([A-Za-z])[-\s]?(\d{1,2})\b", raw) if not plate_match else None
        batch_match = re.search(r"(?:batch\s*#?\s*|#)(\d{2,5})\b", raw, flags=re.IGNORECASE)
        bay_match = re.search(r"\bbay\s*([A-Za-z0-9]+)\b", raw, flags=re.IGNORECASE)

        all_shipments = self.list_shipments()

        # 1. Exact case-insensitive match on shipment_id, truck_number, or bay_location
        lowered = raw.lower()
        for s in all_shipments:
            if (
                s["shipment_id"].lower() == lowered
                or s["truck_number"].lower() == lowered
                or s["bay_location"].lower() == lowered
            ):
                return s

        # 2. If user/camera specified a 2-letter license plate (like KA-19 or DL-01), require BOTH state code AND number to match!
        if plate_match and not batch_match:
            norm_plate = f"{plate_match.group(1).upper()}-{int(plate_match.group(2)):02d}"
            raw_plate = f"{plate_match.group(1).upper()}-{plate_match.group(2)}"
            for s in all_shipments:
                truck_up = s["truck_number"].upper()
                if truck_up in {norm_plate, raw_plate}:
                    return s
            return None

        # 2b. Spoken STT shorthand like "K19" -> matches "KA-19" (first letter + exact number)
        if short_plate_match and not batch_match and not bay_match:
            first_ch = short_plate_match.group(1).upper()
            num_2d = f"{int(short_plate_match.group(2)):02d}"
            for s in all_shipments:
                st_code, st_num = s["truck_number"].upper().split("-", 1)
                if st_code.startswith(first_ch) and st_num == num_2d:
                    return s
            return None

        # 3. Explicit Batch number match (e.g. "Batch 402", "#402", or bare 3-digit batch "402")
        if batch_match or raw.isdigit():
            b_num = batch_match.group(1) if batch_match else raw
            for s in all_shipments:
                if f"#{b_num}" in s["shipment_id"] or s["shipment_id"].endswith(b_num):
                    return s
            return None

        # 4. Explicit Bay match (e.g. "Bay 4")
        if bay_match:
            target_bay = f"bay {bay_match.group(1).lower()}"
            for s in all_shipments:
                if s["bay_location"].lower() == target_bay:
                    return s
            return None

        # 5. Substring match on full identifier (e.g. "KA-19 / BATCH #402")
        for s in all_shipments:
            if (
                s["truck_number"].lower() in lowered
                or s["shipment_id"].lower() in lowered
            ):
                return s

        return None

    def list_shipments(self) -> list[dict[str, Any]]:
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT * FROM shipments ORDER BY CASE WHEN shipment_id = 'Batch #402' THEN 0 ELSE 1 END, shipment_id"
                    )
                    return [dict(r) for r in cur.fetchall()]
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM shipments ORDER BY CASE WHEN shipment_id = 'Batch #402' THEN 0 ELSE 1 END, shipment_id"
                ).fetchall()
                return [dict(r) for r in rows]

    def search_sops(self, query_embedding: list[float], top_k: int = 3) -> list[dict[str, Any]]:
        if self.backend_mode == "postgresql+pgvector":
            vec_literal = "[" + ",".join(f"{v:.6f}" for v in query_embedding) + "]"
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT sop_id, title, category, temp_scope, content, embedding_model,
                               1 - (embedding <=> %s::vector) AS similarity
                        FROM sops
                        ORDER BY embedding <=> %s::vector ASC
                        LIMIT %s;
                        """,
                        (vec_literal, vec_literal, top_k),
                    )
                    rows = cur.fetchall()
                    return [
                        {
                            "sop_id": r["sop_id"],
                            "title": r["title"],
                            "category": r["category"],
                            "temp_scope": r["temp_scope"],
                            "content": r["content"],
                            "embedding_model": r["embedding_model"],
                            "similarity": round(max(0.0, min(1.0, float(r["similarity"]))), 4),
                        }
                        for r in rows
                    ]
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                rows = conn.execute(
                    "SELECT sop_id, title, category, temp_scope, content, embedding_model, embedding_json FROM sops"
                ).fetchall()
            scored: list[dict[str, Any]] = []
            for r in rows:
                emb = json.loads(r["embedding_json"])
                sim = cosine_similarity(query_embedding, emb)
                scored.append(
                    {
                        "sop_id": r["sop_id"],
                        "title": r["title"],
                        "category": r["category"],
                        "temp_scope": r["temp_scope"],
                        "content": r["content"],
                        "embedding_model": r["embedding_model"],
                        "similarity": round(max(0.0, min(1.0, sim)), 4),
                    }
                )
            scored.sort(key=lambda item: item["similarity"], reverse=True)
            return scored[:top_k]

    def check_cold_bays(self, required_temp_range: str = "2–8°C") -> list[dict[str, Any]]:
        req = required_temp_range.lower()
        wants_frozen = "-20" in req or "-25" in req or "frozen" in req
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM cold_bays ORDER BY distance_m ASC")
                    bays = [dict(r) for r in cur.fetchall()]
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                bays = [dict(r) for r in conn.execute("SELECT * FROM cold_bays ORDER BY distance_m ASC").fetchall()]

        if wants_frozen:
            filtered = [b for b in bays if float(b["max_temp_c"]) < 0]
        elif "2" in req or "8" in req or not req.strip():
            filtered = [b for b in bays if float(b["max_temp_c"]) >= 2.0]
        else:
            filtered = bays
        return filtered or bays

    def list_all_bays(self) -> list[dict[str, Any]]:
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM cold_bays ORDER BY distance_m ASC")
                    return [dict(r) for r in cur.fetchall()]
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                return [dict(r) for r in conn.execute("SELECT * FROM cold_bays ORDER BY distance_m ASC").fetchall()]

    def insert_excursion_event(
        self,
        excursion_id: str,
        shipment_id: str,
        detected_temp_c: float,
        duration_mins: int,
        notes: str,
        image_url: str,
        gcs_uri: str | None,
        sha256_hash: str,
        captured_at_utc: str,
    ) -> dict[str, Any]:
        action_id = f"ACT-{uuid.uuid4().hex[:6].upper()}"
        summary = (
            f"Excursion Logged ({excursion_id}): {detected_temp_c:.1f}°C for {duration_mins} mins on {shipment_id} "
            f"+ Immutable Photo Evidence Saved"
        )
        metadata = json.dumps(
            {
                "excursion_id": excursion_id,
                "detected_temp_c": detected_temp_c,
                "duration_mins": duration_mins,
                "image_url": image_url,
                "gcs_uri": gcs_uri,
                "sha256_hash": sha256_hash,
                "captured_at_utc": captured_at_utc,
            }
        )

        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE shipments SET status = 'EXCURSION', updated_at = %s WHERE shipment_id = %s",
                        (captured_at_utc, shipment_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO excursion_events (
                            excursion_id, shipment_id, detected_temp_c, duration_mins,
                            notes, image_url, gcs_uri, sha256_hash, captured_at_utc
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s);
                        """,
                        (
                            excursion_id, shipment_id, detected_temp_c, duration_mins,
                            notes, image_url, gcs_uri, sha256_hash, captured_at_utc,
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO response_actions (
                            action_id, shipment_id, action_type, summary,
                            confirmed_by_voice, metadata_json, executed_at_utc
                        ) VALUES (%s,%s,%s,%s,TRUE,%s,%s);
                        """,
                        (action_id, shipment_id, "LOG_EXCURSION", summary, metadata, captured_at_utc),
                    )
                conn.commit()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                conn.execute(
                    "UPDATE shipments SET status = 'EXCURSION', updated_at = ? WHERE shipment_id = ?",
                    (captured_at_utc, shipment_id),
                )
                conn.execute(
                    """
                    INSERT INTO excursion_events (
                        excursion_id, shipment_id, detected_temp_c, duration_mins,
                        notes, image_url, gcs_uri, sha256_hash, captured_at_utc
                    ) VALUES (?,?,?,?,?,?,?,?,?);
                    """,
                    (
                        excursion_id, shipment_id, detected_temp_c, duration_mins,
                        notes, image_url, gcs_uri, sha256_hash, captured_at_utc,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO response_actions (
                        action_id, shipment_id, action_type, summary,
                        confirmed_by_voice, metadata_json, executed_at_utc
                    ) VALUES (?,?,?,?,1,?,?);
                    """,
                    (action_id, shipment_id, "LOG_EXCURSION", summary, metadata, captured_at_utc),
                )
                conn.commit()

        return {
            "excursion_id": excursion_id,
            "action_id": action_id,
            "shipment_id": shipment_id,
            "detected_temp_c": detected_temp_c,
            "duration_mins": duration_mins,
            "notes": notes,
            "image_url": image_url,
            "gcs_uri": gcs_uri,
            "sha256_hash": sha256_hash,
            "captured_at_utc": captured_at_utc,
        }

    def get_latest_excursion(self, shipment_id: str | None = None) -> dict[str, Any] | None:
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    if shipment_id:
                        cur.execute(
                            "SELECT * FROM excursion_events WHERE shipment_id = %s ORDER BY captured_at_utc DESC LIMIT 1",
                            (shipment_id,),
                        )
                    else:
                        cur.execute("SELECT * FROM excursion_events ORDER BY captured_at_utc DESC LIMIT 1")
                    row = cur.fetchone()
                    return dict(row) if row else None
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                if shipment_id:
                    row = conn.execute(
                        "SELECT * FROM excursion_events WHERE shipment_id = ? ORDER BY captured_at_utc DESC LIMIT 1",
                        (shipment_id,),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM excursion_events ORDER BY captured_at_utc DESC LIMIT 1"
                    ).fetchone()
                return dict(row) if row else None

    def reserve_bay(self, bay_id: str, shipment_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        action_id = f"ACT-{uuid.uuid4().hex[:6].upper()}"
        normalized_bay = bay_id.strip()
        if not normalized_bay.lower().startswith("bay"):
            normalized_bay = f"Bay {normalized_bay}"

        bays = self.list_all_bays()
        matched = next((b for b in bays if b["bay_id"].lower() == normalized_bay.lower()), None)
        if not matched:
            matched = next((b for b in bays if bay_id.lower() in b["bay_id"].lower()), None)
        if not matched:
            raise ValueError(f"Cold storage bay '{bay_id}' not found.")

        target_bay_id = matched["bay_id"]
        summary = f"Backup Cold {target_bay_id} ({matched['temp_range']}, {matched['distance_m']}m) Reserved for {shipment_id} (Confirmed)"
        metadata = json.dumps(
            {
                "bay_id": target_bay_id,
                "temp_range": matched["temp_range"],
                "distance_m": matched["distance_m"],
                "shipment_id": shipment_id,
            }
        )

        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE cold_bays
                        SET status = 'RESERVED', reserved_for_shipment = %s, updated_at = %s
                        WHERE bay_id = %s;
                        """,
                        (shipment_id, now, target_bay_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO response_actions (
                            action_id, shipment_id, action_type, summary,
                            confirmed_by_voice, metadata_json, executed_at_utc
                        ) VALUES (%s,%s,%s,%s,TRUE,%s,%s);
                        """,
                        (action_id, shipment_id, "RESERVE_BAY", summary, metadata, now),
                    )
                conn.commit()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                conn.execute(
                    """
                    UPDATE cold_bays
                    SET status = 'RESERVED', reserved_for_shipment = ?, updated_at = ?
                    WHERE bay_id = ?;
                    """,
                    (shipment_id, now, target_bay_id),
                )
                conn.execute(
                    """
                    INSERT INTO response_actions (
                        action_id, shipment_id, action_type, summary,
                        confirmed_by_voice, metadata_json, executed_at_utc
                    ) VALUES (?,?,?,?,1,?,?);
                    """,
                    (action_id, shipment_id, "RESERVE_BAY", summary, metadata, now),
                )
                conn.commit()

        return {
            "action_id": action_id,
            "bay_id": target_bay_id,
            "temp_range": matched["temp_range"],
            "distance_m": matched["distance_m"],
            "status": "RESERVED",
            "reserved_for_shipment": shipment_id,
            "reserved_at_utc": now,
        }

    def create_qa_escalation(
        self,
        escalation_id: str,
        shipment_id: str,
        excursion_id: str,
        sop_id: str,
        severity: str,
        summary: str,
        image_url: str,
        sha256_hash: str,
        transcript_excerpt: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        action_id = f"ACT-{uuid.uuid4().hex[:6].upper()}"
        action_summary = (
            f"High-Priority QA Alert Dispatched ({escalation_id}) citing {sop_id} — Status: PENDING_QA_DISPOSITION"
        )
        metadata = json.dumps(
            {
                "escalation_id": escalation_id,
                "excursion_id": excursion_id,
                "sop_id": sop_id,
                "severity": severity,
                "image_url": image_url,
                "sha256_hash": sha256_hash,
                "status": "PENDING_QA_DISPOSITION",
            }
        )

        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO qa_escalations (
                            escalation_id, shipment_id, excursion_id, sop_id, severity,
                            summary, image_url, sha256_hash, transcript_excerpt,
                            status, qa_officer_notes, created_at_utc, updated_at_utc
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING_QA_DISPOSITION','',%s,%s);
                        """,
                        (
                            escalation_id, shipment_id, excursion_id, sop_id, severity.upper(),
                            summary, image_url, sha256_hash, transcript_excerpt, now, now,
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO response_actions (
                            action_id, shipment_id, action_type, summary,
                            confirmed_by_voice, metadata_json, executed_at_utc
                        ) VALUES (%s,%s,%s,%s,TRUE,%s,%s);
                        """,
                        (action_id, shipment_id, "QA_ESCALATION", action_summary, metadata, now),
                    )
                conn.commit()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO qa_escalations (
                        escalation_id, shipment_id, excursion_id, sop_id, severity,
                        summary, image_url, sha256_hash, transcript_excerpt,
                        status, qa_officer_notes, created_at_utc, updated_at_utc
                    ) VALUES (?,?,?,?,?,?,?,?,?,'PENDING_QA_DISPOSITION','',?,?);
                    """,
                    (
                        escalation_id, shipment_id, excursion_id, sop_id, severity.upper(),
                        summary, image_url, sha256_hash, transcript_excerpt, now, now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO response_actions (
                        action_id, shipment_id, action_type, summary,
                        confirmed_by_voice, metadata_json, executed_at_utc
                    ) VALUES (?,?,?,?,1,?,?);
                    """,
                    (action_id, shipment_id, "QA_ESCALATION", action_summary, metadata, now),
                )
                conn.commit()

        return {
            "escalation_id": escalation_id,
            "action_id": action_id,
            "shipment_id": shipment_id,
            "excursion_id": excursion_id,
            "sop_id": sop_id,
            "severity": severity.upper(),
            "summary": summary,
            "image_url": image_url,
            "sha256_hash": sha256_hash,
            "transcript_excerpt": transcript_excerpt,
            "status": "PENDING_QA_DISPOSITION",
            "created_at_utc": now,
        }

    def update_qa_disposition(
        self,
        escalation_id: str,
        decision: str,
        qa_officer_notes: str = "",
    ) -> dict[str, Any]:
        """Human-in-the-loop QA Officer disposition endpoint (`QUARANTINE_APPROVED` or `HOLD_FOR_INSPECTION`)."""
        now = utc_now_iso()
        allowed = {"QUARANTINE_APPROVED", "HOLD_FOR_INSPECTION"}
        if decision not in allowed:
            raise ValueError(f"Invalid QA decision '{decision}'. Expected one of {allowed}.")

        shipment_status = "QUARANTINED" if decision == "QUARANTINE_APPROVED" else "QA_HOLD"
        action_id = f"ACT-{uuid.uuid4().hex[:6].upper()}"

        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM qa_escalations WHERE escalation_id = %s", (escalation_id,))
                    esc = cur.fetchone()
                    if not esc:
                        raise ValueError(f"Escalation '{escalation_id}' not found.")
                    shipment_id = esc["shipment_id"]
                    cur.execute(
                        """
                        UPDATE qa_escalations
                        SET status = %s, qa_officer_notes = %s, updated_at_utc = %s
                        WHERE escalation_id = %s;
                        """,
                        (decision, qa_officer_notes, now, escalation_id),
                    )
                    cur.execute(
                        "UPDATE shipments SET status = %s, updated_at = %s WHERE shipment_id = %s",
                        (shipment_status, now, shipment_id),
                    )
                    cur.execute(
                        """
                        UPDATE response_actions
                        SET summary = REPLACE(summary, 'PENDING_QA_DISPOSITION', %s)
                        WHERE shipment_id = %s AND action_type = 'QA_ESCALATION';
                        """,
                        (decision, shipment_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO response_actions (
                            action_id, shipment_id, action_type, summary,
                            confirmed_by_voice, metadata_json, executed_at_utc
                        ) VALUES (%s,%s,'QA_HUMAN_DISPOSITION',%s,FALSE,%s,%s);
                        """,
                        (
                            action_id,
                            shipment_id,
                            f"QA Officer Disposition on {escalation_id}: {decision}",
                            json.dumps({"escalation_id": escalation_id, "decision": decision, "notes": qa_officer_notes}),
                            now,
                        ),
                    )
                    cur.execute("SELECT * FROM qa_escalations WHERE escalation_id = %s", (escalation_id,))
                    updated = dict(cur.fetchone())
                    cur.execute(
                        """
                        INSERT INTO incident_timeline (event_id, shipment_id, stage, title, detail, created_at_utc)
                        VALUES (%s, %s, 'QA_DISPOSITION', %s, %s, %s);
                        """,
                        (
                            f"TL-{uuid.uuid4().hex[:6].upper()}",
                            shipment_id,
                            f"QA Officer reviewed {escalation_id} -> {decision}",
                            qa_officer_notes,
                            now,
                        ),
                    )
                conn.commit()
                return updated
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                esc = conn.execute("SELECT * FROM qa_escalations WHERE escalation_id = ?", (escalation_id,)).fetchone()
                if not esc:
                    raise ValueError(f"Escalation '{escalation_id}' not found.")
                shipment_id = esc["shipment_id"]
                conn.execute(
                    """
                    UPDATE qa_escalations
                    SET status = ?, qa_officer_notes = ?, updated_at_utc = ?
                    WHERE escalation_id = ?;
                    """,
                    (decision, qa_officer_notes, now, escalation_id),
                )
                conn.execute(
                    "UPDATE shipments SET status = ?, updated_at = ? WHERE shipment_id = ?",
                    (shipment_status, now, shipment_id),
                )
                conn.execute(
                    """
                    UPDATE response_actions
                    SET summary = REPLACE(summary, 'PENDING_QA_DISPOSITION', ?)
                    WHERE shipment_id = ? AND action_type = 'QA_ESCALATION';
                    """,
                    (decision, shipment_id),
                )
                conn.execute(
                    """
                    INSERT INTO response_actions (
                        action_id, shipment_id, action_type, summary,
                        confirmed_by_voice, metadata_json, executed_at_utc
                    ) VALUES (?,?,'QA_HUMAN_DISPOSITION',?,0,?,?);
                    """,
                    (
                        action_id,
                        shipment_id,
                        f"QA Officer Disposition on {escalation_id}: {decision}",
                        json.dumps({"escalation_id": escalation_id, "decision": decision, "notes": qa_officer_notes}),
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO incident_timeline (event_id, shipment_id, stage, title, detail, created_at_utc)
                    VALUES (?, ?, 'QA_DISPOSITION', ?, ?, ?);
                    """,
                    (
                        f"TL-{uuid.uuid4().hex[:6].upper()}",
                        shipment_id,
                        f"QA Officer reviewed {escalation_id} -> {decision}",
                        qa_officer_notes,
                        now,
                    ),
                )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM qa_escalations WHERE escalation_id = ?", (escalation_id,)
                ).fetchone()
                return dict(updated)

    def append_timeline_event(
        self,
        shipment_id: str,
        stage: str,
        title: str,
        detail: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        event_id = f"TL-{uuid.uuid4().hex[:6].upper()}"
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO incident_timeline (event_id, shipment_id, stage, title, detail, created_at_utc)
                        VALUES (%s, %s, %s, %s, %s, %s);
                        """,
                        (event_id, shipment_id, stage, title, detail, now),
                    )
                conn.commit()
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO incident_timeline (event_id, shipment_id, stage, title, detail, created_at_utc)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (event_id, shipment_id, stage, title, detail, now),
                )
                conn.commit()
        return {
            "event_id": event_id,
            "shipment_id": shipment_id,
            "stage": stage,
            "title": title,
            "detail": detail,
            "created_at_utc": now,
        }

    def get_dashboard_snapshot(self) -> dict[str, Any]:
        shipments = self.list_shipments()
        cold_bays = self.list_all_bays()
        if self.backend_mode == "postgresql+pgvector":
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM excursion_events ORDER BY captured_at_utc DESC LIMIT 20")
                    excursions = [dict(r) for r in cur.fetchall()]
                    cur.execute("SELECT * FROM response_actions ORDER BY executed_at_utc DESC LIMIT 30")
                    raw_actions = [dict(r) for r in cur.fetchall()]
                    cur.execute("SELECT * FROM qa_escalations ORDER BY created_at_utc DESC LIMIT 20")
                    escalations = [dict(r) for r in cur.fetchall()]
                    cur.execute("SELECT * FROM incident_timeline ORDER BY seq ASC LIMIT 50")
                    timeline = [dict(r) for r in cur.fetchall()]
        else:
            with self._sqlite_lock, self._sqlite_conn() as conn:
                excursions = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM excursion_events ORDER BY captured_at_utc DESC LIMIT 20").fetchall()
                ]
                raw_actions = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM response_actions ORDER BY executed_at_utc DESC LIMIT 30").fetchall()
                ]
                escalations = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM qa_escalations ORDER BY created_at_utc DESC LIMIT 20").fetchall()
                ]
                timeline = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM incident_timeline ORDER BY seq ASC LIMIT 50").fetchall()
                ]

        actions: list[dict[str, Any]] = []
        for a in raw_actions:
            meta = {}
            try:
                meta = json.loads(a.get("metadata_json") or "{}")
            except Exception:
                meta = {}
            actions.append(
                {
                    "action_id": a["action_id"],
                    "shipment_id": a["shipment_id"],
                    "action_type": a["action_type"],
                    "summary": a["summary"],
                    "confirmed_by_voice": bool(a["confirmed_by_voice"]),
                    "metadata": meta,
                    "executed_at_utc": a["executed_at_utc"],
                }
            )

        active_shipment = next((s for s in shipments if s["shipment_id"] == "Batch #402"), shipments[0] if shipments else None)
        return {
            "db_backend": self.backend_mode,
            "active_shipment": active_shipment,
            "shipments": shipments,
            "cold_bays": cold_bays,
            "excursions": excursions,
            "actions": actions,
            "qa_escalations": escalations,
            "timeline": timeline,
        }


_DB_SINGLETON: ColdChainDatabase | None = None


def get_db() -> ColdChainDatabase:
    global _DB_SINGLETON
    if _DB_SINGLETON is None:
        _DB_SINGLETON = ColdChainDatabase()
    return _DB_SINGLETON
