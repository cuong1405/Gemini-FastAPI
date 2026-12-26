#!/usr/bin/python3 -I
"""Configure one Gemini web session locally. Never pass credentials as arguments."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.request

CONFIG = Path("/etc/gemini-fastapi/config.yaml")


def save(data):
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, mode="w", delete=False) as out:
        json.dump(data, out, indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, CONFIG)


def healthy():
    subprocess.run(["systemctl", "restart", "gemini-fastapi.service"], check=True)
    for _ in range(45):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2) as res:
                if json.load(res).get("ok"):
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(2)
    return False


def main():
    if os.geteuid() or not os.isatty(0):
        raise SystemExit("Run with sudo in an interactive terminal.")
    os.umask(0o077)
    original = json.loads(CONFIG.read_text())
    updated = json.loads(CONFIG.read_text())
    with tempfile.TemporaryDirectory(dir="/run") as work:
        path = Path(work) / "paste-Gemini-Cookie-value-here"
        subprocess.run(["/usr/bin/nano", "--ignorercfiles", "--nowrap", str(path)], check=True)
        value = path.read_text().strip() if path.exists() else ""
    if value.lower().startswith("cookie:"):
        value = value[7:].strip()
    if not value.isprintable() or not any(
        key.strip() == "__Secure-1PSID" and val.strip()
        for key, _, val in (part.partition("=") for part in value.split(";"))
    ):
        raise SystemExit("Missing or invalid single-line Cookie header. Nothing changed.")
    updated["gemini"]["clients"][0]["cookies"] = value
    save(updated)
    passed = False
    try:
        print("Checking signed-in gateway health...")
        passed = healthy()
    finally:
        if not passed:
            save(original)
            print("Restored previous configuration.")
            healthy()
    if not passed:
        raise SystemExit("Sign-in failed.")
    print("Signed-in gateway healthy.")


if __name__ == "__main__":
    main()
