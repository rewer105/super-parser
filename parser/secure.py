"""Private reports. No plaintext fallback, shell commands or data in stdout."""
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import pilot
from .full import full_audit


def recipients(path):
    keys = path.read_text(encoding="ascii").splitlines()
    if not 1 <= len(keys) <= 2 or len(set(keys)) != len(keys):
        raise ValueError("Invalid recipient list")
    if any(not re.fullmatch(r"age1pq1[a-z0-9]{1952}", k) for k in keys):
        raise ValueError("Expected an age hybrid public key")
    return keys


def encrypt(data, keys):
    cmd = ["age", "--encrypt"]
    for key in keys:
        cmd.extend(["-r", key])
    result = subprocess.run(cmd, input=data, capture_output=True, timeout=60, check=True)
    if not result.stdout.startswith(b"age-encryption.org/v1\n"):
        raise ValueError("Unexpected output")
    return result.stdout


def build(mode, keys, runner):
    lines, files = [], {}
    started = datetime.now(timezone.utc)
    collect = pilot.audit if mode == "pilot" else lambda fetch, emit: full_audit(fetch, emit, files)
    try:
        ok = runner(lines.append, collect)
    except Exception as exc:
        lines.append("Сбой обработки — " + type(exc).__name__)
        ok = None
    status = "failed" if ok is None else ("complete" if ok else "partial")
    lines.insert(0, f"Режим {mode} · результат {status} · начало {started.isoformat()}")
    files["summary.md"] = ("\n\n".join(lines)+"\n").encode()
    files["manifest.json"] = json.dumps({
        "version": 2, "mode": mode, "status": status, "started": started.isoformat(),
        "finished": datetime.now(timezone.utc).isoformat(),
        "run_id": os.getenv("GITHUB_RUN_ID"), "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        "sha": os.getenv("GITHUB_SHA")}, indent=2).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return encrypt(buf.getvalue(), keys), status


def publish(mode, output, keyfile, runner=pilot.run):
    if mode not in ("pilot", "full") or output.exists():
        raise ValueError("Invalid invocation")
    keys = recipients(keyfile)
    encrypt(b"preflight", keys)  # age verifies the checksum before any site request
    cipher, status = build(mode, keys, runner)
    output.mkdir(mode=0o700)
    with (output / "report.zip.age").open("xb") as file:
        file.write(cipher)
    return status


def main(mode):
    try:
        status = publish(mode, Path("sealed"), Path("recipients.txt"))
    except Exception:
        print("Report unavailable. Check configuration and encryption.")
        return 1
    print("Encrypted report ready.")
    return 2 if status == "failed" else 0


if __name__ == "__main__":
    sys.exit(main(os.environ.get("REPORT_MODE", "pilot")))
