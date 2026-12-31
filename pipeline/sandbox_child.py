"""Runs model-written snippets. Started by pipeline/sandbox.py as a separate process; never import it.

Usage: python -I sandbox_child.py <base folder>
Reads one JSON request per line ({"code", "excel_path", "state", "folder"}) and answers one JSON line each.

The parent already gives it no secrets in the environment. On top of that, an audit hook refuses the network,
other processes, native code and any file outside its folder. An audit hook stops mistakes and prompt injection,
but it is not a hard security boundary: for untrusted users, run the whole service in a locked-down container.
"""
import io
import json
import os
import re
import sys
import traceback
from pathlib import Path
from types import ModuleType

import openpyxl
import pandas as pd

MEMORY_LIMIT = 2 * 1024**3  # only enforced where the "resource" module exists (Linux, macOS)

BLOCKED_PREFIXES = (
    "socket.", "subprocess.", "ctypes.", "winreg.", "_winapi.", "ftplib.", "http.", "smtplib.", "urllib.", "webbrowser.",
    "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.system", "os.startfile", "os.kill", "os.putenv", "pty.",
    "gc.", "sys.addaudithook", "sys.settrace", "sys.setprofile", "signal.",
)
# Event -> positions of its path arguments. All of them change or list the file system.
PATH_EVENTS = {
    "os.listdir": (0,), "os.scandir": (0,), "os.chdir": (0,), "os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,),
    "os.truncate": (0,), "os.chmod": (0,), "os.chown": (0,), "os.utime": (0,), "os.rename": (0, 1), "os.link": (0, 1),
    "os.symlink": (0, 1), "shutil.rmtree": (0,),
}
READ_ONLY_EVENTS = {"os.listdir", "os.scandir"}


def install_guard(base: str) -> None:
    """Limit this process for good: audit hooks can't be removed."""
    realpath, normcase, fspath, separator = os.path.realpath, os.path.normcase, os.fspath, os.sep
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def prefix(path: str) -> str:
        return normcase(realpath(path)).rstrip(separator) + separator

    writable = (prefix(base),)
    # Python itself, so imports keep working, and the time zone data.
    readable = writable + tuple({prefix(p) for p in (sys.prefix, sys.base_prefix, "/usr/share/zoneinfo") if os.path.isdir(p)})
    devices = {normcase(os.devnull), "/dev/urandom"}

    def refuse(what: str) -> None:
        raise PermissionError(f"Not allowed in the sandbox: {what}")

    def check(path, roots: tuple) -> None:
        if isinstance(path, int) or path is None and roots is readable:
            return  # an already open file, or the current folder
        text = fspath(path) if path is not None else "."
        text = text.decode() if isinstance(text, bytes) else text
        if normcase(text) not in devices and not (normcase(realpath(text)) + separator).startswith(roots):
            refuse(f"access to {text}. Use only `excel_path` and new files next to it")

    def hook(event: str, args: tuple) -> None:
        if event == "open":
            path, mode, flags = args
            writes = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & write_flags)
            check(path, writable if writes else readable)
        elif event in PATH_EVENTS:
            for position in PATH_EVENTS[event]:
                check(args[position], readable if event in READ_ONLY_EVENTS else writable)
        elif event.startswith(BLOCKED_PREFIXES):
            refuse(event)

    sys.addaudithook(hook)


def warm_up(base: str) -> None:
    """Trigger the lazy imports and system look-ups of pandas and openpyxl before they are refused."""
    path = os.path.join(base, "warm_up.xlsx")
    pd.DataFrame({"a": [1, "x"], "b": pd.to_datetime(["2024-01-01", None])}).to_excel(path, index=False)
    pd.read_excel(path).to_string()
    openpyxl.load_workbook(path, read_only=True).close()
    os.remove(path)


def run(code: str, excel_path: str, state: dict | None) -> dict:
    # One namespace for globals and locals, so functions in the snippet can see its top-level names.
    injected = {
        "__name__": "__main__", "__builtins__": __builtins__, "openpyxl": openpyxl, "pd": pd, "pandas": pd,
        "json": json, "re": re, "Path": Path, "excel_path": excel_path,
    }
    if state is not None:
        injected["state"] = state
    namespace = dict(injected)
    sys.stdout = sys.stderr = captured = io.StringIO()
    try:
        exec(code, namespace)  # noqa: S102 - the reason this process exists
    except BaseException:  # noqa: BLE001 - includes exit(), which must not stop this process
        return {"error": traceback.format_exc()}
    result: dict = {}
    if captured.getvalue():
        result["stdout"] = captured.getvalue()
    new_vars = {
        k: v
        for k, v in namespace.items()
        if k not in injected and not k.startswith("_") and not callable(v) and not isinstance(v, ModuleType)
    }
    if new_vars:
        result["locals"] = new_vars
    return result


def main(base: str) -> None:
    # Keep the pipe to the parent private; snippets get an empty stdin and a captured stdout.
    requests = os.fdopen(os.dup(0), "r", encoding="utf-8")
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    os.dup2(null, 1)

    sys.dont_write_bytecode = True
    warm_up(base)
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    except ImportError:
        pass
    install_guard(base)

    dumps, loads = json.dumps, json.loads
    for line in requests:
        request = loads(line)
        os.chdir(request["folder"])
        result = run(request["code"], request["excel_path"], request["state"])
        os.chdir(base)
        try:
            reply = dumps(result, default=str)
        except Exception as exc:  # noqa: BLE001 - e.g. a dict with keys JSON can't write
            reply = dumps({"stdout": result.get("stdout", ""), "locals": {}, "note": str(exc)})
        replies.write(reply + "\n")
        replies.flush()


if __name__ == "__main__":
    main(sys.argv[1])
