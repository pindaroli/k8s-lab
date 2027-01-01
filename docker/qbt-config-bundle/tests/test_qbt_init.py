#!/usr/bin/env python3
"""Unit tests for docker/qbt-config-bundle/qbt_init.py."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest

BUNDLE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BUNDLE_DIR))

import qbt_init  # noqa: E402

SYNTHETIC_QB_CONF = r"""[Application]
MemoryWorkingSetLimit=8192

[AutoRun]
OnTorrentAdded\Enabled=true
enabled=true
program=/scripts/trigger-job.sh \"%F\" \"%L\"

[BitTorrent]
%23Session\Interface=tun0
%23Session\InterfaceAddress=10.255.0.1
%23Session\InterfaceName=tun0
Session\Port=30661
Session\SSL\Port=13432
Session\Tags=e2e-a, e2e-b, custom-keep, e2e-test-a

[LegalNotice]
Accepted=true

[Meta]
MigrationVersion=12

[Network]
Cookies=@Invalid()
PortForwardingEnabled=false

[Preferences]
WebUI\AuthSubnetWhitelist=10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8
WebUI\AuthSubnetWhitelistEnabled=true
WebUI\CSRFProtection=false
WebUI\HostHeaderValidation=false
Connection\ResolvePeerCountries=true
MailNotification\password=old-dummy-secret-value
MailNotification\email=old@example.invalid

[RSS]
AutoDownloader\DownloadRepacks=true
AutoDownloader\SmartEpisodeFilter=s(\\d+)e(\\d+), (\\d+)x(\\d+), "(\\d{4}[.\\-]\\d{1,2}[.\\-]\\d{1,2})", "(\\d{1,2}[.\\-]\\d{1,2}[.\\-]\\d{4})"

[WebUI]
Address=*
Password_PBKDF2="@ByteArray(DUMMY_SALT:DUMMY_HASH_FOR_TEST_ONLY)"
ServerDomains=*
"""

SYNTHETIC_QB_FW_CONF = r"""[Application]
MemoryWorkingSetLimit=384

[AutoRun]
enabled=false
program=

[BitTorrent]
Session\Port=30662
Session\SSL\Port=38597
Session\Tags=drain-failed, e2e-a, e2e-d, user-tag-1

[Meta]
MigrationVersion=12

[Network]
PortForwardingEnabled=false

[Preferences]
Connection\ResolvePeerCountries=true

[WebUI]
Address=*
CSRFProtection=false
HostHeaderValidation=false
Password_PBKDF2="@ByteArray(DUMMY_FW_SALT:DUMMY_FW_HASH_ONLY)"
Port=8085
ServerDomains=*
"""

TEST_ENV = {
    "PROWLARR_API_KEY": "SYNTHETIC-PROWLARR-KEY-1234567890",
    "SMTP_HOST": "smtp.example.invalid",
    "SMTP_PORT": "465",
    "SMTP_USER": "sender@example.invalid",
    "SMTP_PASS": "SYNTHETIC-SMTP-PASS-VALUE",
    "SMTP_FROM": "noreply@example.invalid",
}


class TestQbtInit(unittest.TestCase):
    def _run_with_capture(self, config_dir: Path, profile: str, env: dict[str, str]):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = qbt_init.run_init(
                BUNDLE_DIR,
                config_dir,
                profile,
                env,
                uid=os.getuid(),
                gid=os.getgid(),
            )
        return summary, buf.getvalue()

    def test_qb_profile_preserves_quirks_purges_stale_webui_and_redacts_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "qBittorrent"
            engines = cfg / "nova3" / "engines"
            engines.mkdir(parents=True)
            (engines / "__init__.py").write_text("", encoding="utf-8")
            (engines / "nyaa.py.broken").write_text("broken", encoding="utf-8")
            (engines / "rutor.log").write_text("log", encoding="utf-8")
            (engines / "jackett.py.disabled").write_text("disabled", encoding="utf-8")
            (engines / "extra_unknown.py").write_text("extra", encoding="utf-8")
            (cfg / "qBittorrent.conf").write_text(SYNTHETIC_QB_CONF, encoding="utf-8")
            (cfg / "BT_backup").mkdir()
            sentinel_bt = cfg / "BT_backup" / "abc.fastresume"
            sentinel_bt.write_text("KEEP", encoding="utf-8")

            summary1, logs1 = self._run_with_capture(cfg, "qb", TEST_ENV)
            self.assertGreater(summary1["changed"], 0)
            self.assertEqual(summary1["engines_removed"], 4)

            # Verify no secret or PII leaks in stdout logs
            for secret_val in (
                TEST_ENV["PROWLARR_API_KEY"],
                TEST_ENV["SMTP_PASS"],
                TEST_ENV["SMTP_USER"],
                TEST_ENV["SMTP_FROM"],
                TEST_ENV["SMTP_HOST"],
                "DUMMY_HASH_FOR_TEST_ONLY",
            ):
                self.assertNotIn(secret_val, logs1)

            conf_text = (cfg / "qBittorrent.conf").read_text(encoding="utf-8")

            # Unmanaged quirky keys preserved byte-for-byte
            self.assertIn("%23Session\\Interface=tun0\n", conf_text)
            self.assertIn("%23Session\\InterfaceAddress=10.255.0.1\n", conf_text)
            self.assertIn("Cookies=@Invalid()\n", conf_text)
            self.assertIn('Password_PBKDF2="@ByteArray(DUMMY_SALT:DUMMY_HASH_FOR_TEST_ONLY)"\n', conf_text)
            self.assertIn("Session\\SSL\\Port=13432\n", conf_text)
            self.assertIn("MigrationVersion=12\n", conf_text)
            self.assertIn(
                'AutoDownloader\\SmartEpisodeFilter=s(\\\\d+)e(\\\\d+), (\\\\d+)x(\\\\d+), "(\\\\d{4}[.\\\\-]\\\\d{1,2}[.\\\\-]\\\\d{1,2})", "(\\\\d{1,2}[.\\\\-]\\\\d{1,2}[.\\\\-]\\\\d{4})"\n',
                conf_text,
            )
            self.assertIn('program=/scripts/trigger-job.sh \\"%F\\" \\"%L\\"\n', conf_text)

            # Set-subtraction keeps custom tag and drops e2e-*
            self.assertIn("Session\\Tags=custom-keep\n", conf_text)
            self.assertNotIn("e2e-", conf_text)

            # Parse sections simply to verify [Preferences] purged and [WebUI] unprefixed
            sections: dict[str, list[str]] = {}
            cur = None
            for line in conf_text.splitlines():
                if line.startswith("[") and line.endswith("]"):
                    cur = line[1:-1]
                    sections[cur] = []
                elif cur:
                    sections[cur].append(line)

            pref_keys = [l.split("=", 1)[0] for l in sections["Preferences"] if "=" in l]
            self.assertFalse(any(k.startswith("WebUI\\") for k in pref_keys))
            self.assertIn("MailNotification\\SMTPEncryptionType=SMTPS", sections["Preferences"])
            self.assertIn("MailNotification\\email=sender@example.invalid", sections["Preferences"])
            self.assertIn("MailNotification\\sender=noreply@example.invalid", sections["Preferences"])
            self.assertIn("MailNotification\\smtp_server=smtp.example.invalid", sections["Preferences"])
            self.assertFalse(any("smtp_port" in k.lower() for k in pref_keys))

            webui_lines = sections["WebUI"]
            self.assertIn("AuthSubnetWhitelistEnabled=true", webui_lines)
            self.assertIn("CSRFProtection=false", webui_lines)
            self.assertIn("HostHeaderValidation=false", webui_lines)
            self.assertIn("UseUPnP=false", webui_lines)
            self.assertIn("Session\\DiskIOReadMode=DisableOSCache", sections["BitTorrent"])
            self.assertIn("Session\\DiskIOWriteMode=DisableOSCache", sections["BitTorrent"])

            # Permissions 0600 on sensitive files
            self.assertEqual(stat.S_IMODE((cfg / "qBittorrent.conf").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((engines / "prowlarr.json").stat().st_mode), 0o600)

            # prowlarr.json URL matches qb profile
            prowlarr_cfg = json.loads((engines / "prowlarr.json").read_text(encoding="utf-8"))
            self.assertEqual(prowlarr_cfg["url"], "http://servarr-prowlarr.arr.svc.cluster.local:9696")
            self.assertEqual(prowlarr_cfg["api_key"], TEST_ENV["PROWLARR_API_KEY"])

            # Engines exact set: 79 .py + rutor.json + rutor.ico + preserved __init__.py + prowlarr.json
            engine_files = sorted(p.name for p in engines.iterdir() if p.is_file())
            py_files = [n for n in engine_files if n.endswith(".py") and n != "__init__.py"]
            self.assertEqual(len(py_files), 79)
            self.assertIn("rutor.json", engine_files)
            self.assertIn("rutor.ico", engine_files)
            self.assertIn("__init__.py", engine_files)
            self.assertIn("prowlarr.json", engine_files)
            self.assertNotIn("nyaa.py.broken", engine_files)
            self.assertNotIn("extra_unknown.py", engine_files)

            # BT_backup untouched
            self.assertEqual(sentinel_bt.read_text(encoding="utf-8"), "KEEP")

            # Idempotency check: second run produces changed=0 and identical mtime
            mtime_conf_before = (cfg / "qBittorrent.conf").stat().st_mtime_ns
            mtime_prowlarr_before = (engines / "prowlarr.json").stat().st_mtime_ns
            mtime_cats_before = (cfg / "categories.json").stat().st_mtime_ns
            mtime_wcd_before = (cfg / "web_clientdata.json").stat().st_mtime_ns
            time.sleep(0.02)

            summary2, _ = self._run_with_capture(cfg, "qb", TEST_ENV)
            self.assertEqual(summary2["changed"], 0)
            self.assertEqual((cfg / "qBittorrent.conf").stat().st_mtime_ns, mtime_conf_before)
            self.assertEqual((engines / "prowlarr.json").stat().st_mtime_ns, mtime_prowlarr_before)
            self.assertEqual((cfg / "categories.json").stat().st_mtime_ns, mtime_cats_before)
            self.assertEqual((cfg / "web_clientdata.json").stat().st_mtime_ns, mtime_wcd_before)

    def test_qb_fw_profile_preserves_drain_failed_and_hardening(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "qBittorrent"
            cfg.mkdir(parents=True)
            (cfg / "qBittorrent.conf").write_text(SYNTHETIC_QB_FW_CONF, encoding="utf-8")

            env_587 = dict(TEST_ENV, SMTP_PORT="587")
            self._run_with_capture(cfg, "qb-fw", env_587)
            conf_text = (cfg / "qBittorrent.conf").read_text(encoding="utf-8")

            self.assertIn("MemoryWorkingSetLimit=384\n", conf_text)
            self.assertIn("Session\\Port=30662\n", conf_text)
            self.assertIn("Port=8085\n", conf_text)
            self.assertIn("AuthSubnetWhitelistEnabled=false\n", conf_text)
            self.assertIn("enabled=false\n", conf_text)
            self.assertIn("program=\n", conf_text)
            self.assertIn("Session\\Tags=drain-failed, user-tag-1\n", conf_text)
            self.assertNotIn("e2e-", conf_text)
            self.assertIn("MailNotification\\SMTPEncryptionType=STARTTLS\n", conf_text)

            prowlarr_cfg = json.loads((cfg / "nova3" / "engines" / "prowlarr.json").read_text(encoding="utf-8"))
            self.assertEqual(prowlarr_cfg["url"], "https://prowlarr-internal.pindaroli.org")

            cats = json.loads((cfg / "categories.json").read_text(encoding="utf-8"))
            self.assertEqual(len(cats), 10)
            self.assertEqual(cats["radarr"]["share_limits_mode"], "Default")

    def test_smtp_encryption_port_mapping_and_errors(self):
        self.assertEqual(
            qbt_init.build_smtp_prefs(dict(TEST_ENV, SMTP_PORT="25"))["MailNotification\\SMTPEncryptionType"],
            "None",
        )
        with self.assertRaises(qbt_init.ConfigBundleError):
            qbt_init.build_smtp_prefs(dict(TEST_ENV, SMTP_PORT="2525"))
        with self.assertRaises(qbt_init.ConfigBundleError):
            qbt_init.build_smtp_prefs({k: v for k, v in TEST_ENV.items() if k != "SMTP_PASS"})

    def test_safeguard_preserves_password_pbkdf2_if_only_in_preferences(self):
        raw = '[Preferences]\nWebUI\\Password_PBKDF2="@ByteArray(ONLY_HERE)"\nWebUI\\CSRFProtection=true\n'
        patched, _ = qbt_init.patch_qt_ini(
            raw,
            {"WebUI": {"CSRFProtection": "false"}},
            purge_key_prefixes={"Preferences": ["WebUI\\"]},
        )
        self.assertIn('WebUI\\Password_PBKDF2="@ByteArray(ONLY_HERE)"', patched)
        self.assertNotIn("WebUI\\CSRFProtection=", patched)


if __name__ == "__main__":
    unittest.main()
