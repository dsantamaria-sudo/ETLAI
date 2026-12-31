"""Runs model-written code (agent snippets and every solution.py) in a separate, restricted process.

The process gets no API keys, works on a copy of the Excel in a temporary folder, and is killed on timeout.
What it may touch is limited in sandbox_child.py. It is reused between calls because importing pandas is slow,
but each call has a new namespace and a new folder.
"""
import atexit
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

TIMEOUT_SECONDS = 60
START_TIMEOUT_SECONDS = 60
CHILD = Path(__file__).with_name("sandbox_child.py")
# Windows can't start Python without SYSTEMROOT. Nothing else is inherited, keys least of all.
INHERITED = ("SYSTEMROOT", "LANG", "TZ")


class _Child:
    def __init__(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="etlai_sandbox_")).resolve()
        env = {k: os.environ[k] for k in INHERITED if k in os.environ}
        env.update(TEMP=str(self.base), TMP=str(self.base), TMPDIR=str(self.base), OPENBLAS_NUM_THREADS="1")
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-X", "utf8", str(CHILD), str(self.base)],
            cwd=self.base,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            start_new_session=os.name != "nt",
        )
        self.replies: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.timeout = START_TIMEOUT_SECONDS + TIMEOUT_SECONDS  # the first call also waits for the imports

    def _read(self) -> None:
        for line in self.process.stdout:
            self.replies.put(line)
        self.replies.put("")  # the process ended

    def ask(self, request: dict) -> str:
        """One reply line, or "" if the process died. Raises queue.Empty on timeout."""
        try:
            self.process.stdin.write(json.dumps(request, default=str) + "\n")
            self.process.stdin.flush()
        except OSError:
            return ""
        reply = self.replies.get(timeout=self.timeout)
        self.timeout = TIMEOUT_SECONDS
        return reply

    def close(self) -> None:
        if self.process.poll() is None:
            if os.name == "nt":  # the venv's python.exe starts the real interpreter as a child
                subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                self.process.kill()
        self.process.wait(timeout=10)
        shutil.rmtree(self.base, ignore_errors=True)


_child: _Child | None = None
_lock = threading.Lock()


def _stop() -> None:
    global _child
    if _child is not None:
        _child.close()
        _child = None


atexit.register(_stop)


def _keep_outputs(folder: Path, excel: Path) -> None:
    """Copy <excel name>_*.xlsx created by the script next to the real Excel. Anything else is discarded."""
    for path in folder.glob("*.xlsx"):
        if path.name.startswith(f"{excel.stem}_") and path.is_file() and not path.is_symlink():
            shutil.copyfile(path, excel.with_name(path.name))


def _real_paths(value, folder: str, real: str):
    """Replace the temporary folder by the Excel's real one in the result, e.g. in output_path."""
    if isinstance(value, dict):
        return {k: _real_paths(v, folder, real) for k, v in value.items()}
    if isinstance(value, list):
        return [_real_paths(v, folder, real) for v in value]
    if isinstance(value, str) and "etlai_sandbox_" in value:
        # Inside printed JSON the backslashes of Windows paths are doubled.
        return value.replace(folder.replace("\\", "\\\\"), real.replace("\\", "\\\\")).replace(folder, real)
    return value


def execute(code: str, excel_path: str, state: dict | None = None, *, keep_outputs: bool = False) -> dict:
    """Run a script with `excel_path` and `state` defined. Returns {"stdout", "locals"} or {"error": traceback}."""
    global _child
    excel = Path(excel_path)
    if not excel.is_file():
        return {"error": f"FileNotFoundError: {excel_path}"}
    with _lock:
        if _child is None or _child.process.poll() is not None:
            _stop()
            _child = _Child()
        folder = _child.base / uuid.uuid4().hex
        folder.mkdir()
        copy = folder / excel.name
        shutil.copyfile(excel, copy)
        request = {
            "code": code,
            "excel_path": str(copy),
            "state": None if state is None else {**state, "excel_path": str(copy)},
            "folder": str(folder),
        }
        try:
            reply = _child.ask(request)
        except queue.Empty:
            _stop()
            return {"error": f"TimeoutError: the script took more than {TIMEOUT_SECONDS} seconds and was stopped."}
        if not reply:
            _stop()
            return {"error": "RuntimeError: the script crashed its process (it may have run out of memory)."}
        result = _real_paths(json.loads(reply), str(folder), str(excel.parent))
        if keep_outputs and "error" not in result:
            _keep_outputs(folder, excel)
        shutil.rmtree(folder, ignore_errors=True)
        return result
