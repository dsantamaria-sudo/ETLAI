"""Settings of the web demo, from environment variables. Without any of them it runs in local mode, without limits."""
import os


def _number(name: str, default: int) -> int:
    return int(os.environ.get(name) or default)


# Public mode: visitors give an email, usage is limited and nothing they do teaches the system.
PUBLIC = os.environ.get("ETLAI_PUBLIC", "").lower() in ("1", "true", "yes")
FILES_PER_EMAIL = _number("ETLAI_FILES_PER_EMAIL", 2)
FILES_PER_DAY = _number("ETLAI_FILES_PER_DAY", 5)
FIXES_PER_FILE = _number("ETLAI_FIXES_PER_FILE", 3)
CONTACT = os.environ.get("ETLAI_CONTACT", "")  # shown in the privacy notice

# Azure Table Storage endpoint for the usage records (https://<account>.table.core.windows.net), read with the app's
# managed identity. Empty: a local file.
TABLE_ENDPOINT = os.environ.get("ETLAI_TABLE_ENDPOINT", "")
# Where paused and finished jobs are kept, in the same storage account unless told otherwise.
BLOB_ENDPOINT = os.environ.get("ETLAI_BLOB_ENDPOINT") or TABLE_ENDPOINT.replace(".table.", ".blob.")

ALLOWED_HOSTS = ["127.0.0.1", "localhost", *filter(None, os.environ.get("ETLAI_ALLOWED_HOSTS", "").split(","))]
if os.environ.get("CONTAINER_APP_NAME") and os.environ.get("CONTAINER_APP_ENV_DNS_SUFFIX"):  # set by Azure
    ALLOWED_HOSTS.append(f"{os.environ['CONTAINER_APP_NAME']}.{os.environ['CONTAINER_APP_ENV_DNS_SUFFIX']}")
