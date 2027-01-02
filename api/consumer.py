"""The worker container: takes jobs from the queue and runs them. Azure starts it when there are messages.

Usage: python -m api.consumer
"""
import logging

from dotenv import load_dotenv

load_dotenv()

from api import settings  # noqa: E402
from api.backend import AzureBackend  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    if not settings.BLOB_ENDPOINT:
        raise SystemExit("Set ETLAI_TABLE_ENDPOINT: the local demo doesn't need a separate worker.")
    backend = AzureBackend.connect(work_here=True)
    print("Waiting for jobs", flush=True)
    backend.work()
