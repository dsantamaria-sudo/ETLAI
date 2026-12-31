"""Who uploaded what and when, to apply the limits of the public demo.

The email isn't verified, so the limit per email is only a courtesy; the daily limit is what bounds the cost.
Records are deleted after KEEP_DAYS. Assumes a single API process (one replica).
"""
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api import settings

KEEP_DAYS = 90
EMAIL = re.compile(r"[^@\s]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)+", re.IGNORECASE)
_lock = threading.Lock()


class LimitReached(Exception):
    pass


def normalize(email: str) -> str | None:
    """Lower-case email without a +tag, or None if it doesn't look like one."""
    email = email.strip().lower()
    if len(email) > 200 or not EMAIL.fullmatch(email):
        return None
    user, domain = email.split("@")
    return f"{user.split('+')[0]}@{domain}"


class FileStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def add(self, record: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

    def delete(self, records: list[dict]) -> None:
        ids = {r["id"] for r in records}
        kept = [r for r in self.all() if r["id"] not in ids]
        self.path.write_text("".join(json.dumps(r) + "\n" for r in kept), encoding="utf-8")


class TableStore:
    """Azure Table Storage. One small partition: a few records a day for 90 days."""

    PARTITION = "usage"

    def __init__(self, table) -> None:
        self.table = table

    @classmethod
    def connect(cls, endpoint: str) -> "TableStore":
        from azure.data.tables import TableServiceClient
        from azure.identity import DefaultAzureCredential

        service = TableServiceClient(endpoint=endpoint, credential=DefaultAzureCredential())
        return cls(service.create_table_if_not_exists("usage"))

    def all(self) -> list[dict]:
        rows = self.table.query_entities("PartitionKey eq @p", parameters={"p": self.PARTITION})
        return [{"id": r["RowKey"], "email": r["email"], "time": r["time"]} for r in rows]

    def add(self, record: dict) -> None:
        self.table.create_entity(
            {"PartitionKey": self.PARTITION, "RowKey": record["id"], "email": record["email"], "time": record["time"]}
        )

    def delete(self, records: list[dict]) -> None:
        for r in records:
            self.table.delete_entity(self.PARTITION, r["id"])


class Usage:
    def __init__(self, store) -> None:
        self.store = store

    def register(self, email: str, job_id: str) -> None:
        """Count one upload, or raise LimitReached. Also deletes the expired records."""
        now = datetime.now(timezone.utc)
        with _lock:
            records = self.store.all()
            expired = [r for r in records if datetime.fromisoformat(r["time"]) < now - timedelta(days=KEEP_DAYS)]
            if expired:
                self.store.delete(expired)
                records = [r for r in records if r not in expired]
            if sum(r["email"] == email for r in records) >= settings.FILES_PER_EMAIL:
                raise LimitReached(f"You have used your {settings.FILES_PER_EMAIL} trial files. Thanks for trying the demo!")
            if sum(datetime.fromisoformat(r["time"]).date() == now.date() for r in records) >= settings.FILES_PER_DAY:
                raise LimitReached("The demo has reached its file limit for today. Please try again tomorrow.")
            self.store.add({"id": job_id, "email": email, "time": now.isoformat()})


def connect(local_path: Path) -> Usage:
    return Usage(TableStore.connect(settings.TABLE_ENDPOINT) if settings.TABLE_ENDPOINT else FileStore(local_path))
