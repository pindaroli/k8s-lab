#!/usr/bin/env python3
import datetime
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request

LOG_FILE = "/mnt/oliraid/bin/sync-flood-check.log"
TELEGRAM_ALERT_ID = "3"


def get_reset_reason() -> str:
    proc = subprocess.run(
        ["journalctl", "-b", "0", "-k", "--no-pager"],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in proc.stdout.splitlines():
        if "Previous system reset reason" in line:
            return line.split("Previous system reset reason", 1)[1].strip()
    return "(not found)"


def get_telegram_config():
    for _ in range(6):
        proc = subprocess.run(
            ["midclt", "call", "alertservice.get_instance", TELEGRAM_ALERT_ID],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            attrs = data.get("attributes") or {}
            if attrs.get("bot_token") and attrs.get("chat_ids"):
                return attrs["bot_token"], attrs["chat_ids"]
        time.sleep(5)
    raise RuntimeError("Could not read TrueNAS Telegram alertservice config")


def send_telegram(message: str) -> None:
    token, chat_ids = get_telegram_config()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat_id in chat_ids:
        payload = urllib.parse.urlencode(
            {"chat_id": chat_id, "text": message}
        ).encode("utf-8")
        req = urllib.request.Request(url, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Telegram HTTP {resp.status}")


def log_line(text: str) -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{ts} | {text}\n")


def main() -> int:
    is_test = "--test" in sys.argv[1:]
    reason = get_reset_reason()
    bios = subprocess.run(
        ["dmidecode", "-s", "bios-version"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    kernel = subprocess.run(
        ["uname", "-r"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    is_sync_flood = "0x08000800" in reason

    log_line(f"test={is_test} | sync_flood={is_sync_flood} | bios={bios} | kernel={kernel} | {reason}")

    if is_sync_flood or is_test:
        prefix = "🧪 [TEST] Alert TrueNAS Sync Flood attivo" if is_test else "🚨 TrueNAS: rilevato Data Fabric Sync Flood (0x08000800)"
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        msg = (
            f"{prefix}\n"
            f"Data/ora: {ts}\n"
            f"BIOS: {bios} | Kernel: {kernel}\n"
            f"Reset reason: {reason}"
        )
        send_telegram(msg)
        print("OK: Telegram notification sent")
    else:
        print(f"OK: Clean boot ({reason}), no alert sent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
