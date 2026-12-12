import json
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import ccswitch_craft as craft  # noqa: E402


def make_test_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE providers (
            id TEXT PRIMARY KEY,
            app_type TEXT,
            name TEXT,
            settings_config TEXT,
            website_url TEXT,
            category TEXT,
            created_at INTEGER,
            sort_index INTEGER,
            notes TEXT,
            meta TEXT,
            is_current INTEGER,
            in_failover_queue INTEGER
        )"""
    )
    conn.execute(
        """INSERT INTO providers VALUES
           ('codex-official','codex','OpenAI Official','{"auth":{},"config":""}',NULL,'official',0,0,NULL,'{}',1,0)"""
    )
    conn.commit()
    conn.close()


class TestCCSwitchCraft(unittest.TestCase):
    def test_sidebar_prunes_to_requested_apps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "visibleApps": {
                            "claude": True,
                            "claude-desktop": True,
                            "codex": False,
                            "gemini": True,
                            "opencode": True,
                            "pi": True,
                        }
                    }
                ),
                encoding="utf-8",
            )
            res = craft.prune_sidebar(settings, ["claude", "claude-desktop", "codex", "opencode"])
            self.assertEqual(
                res,
                {
                    "claude": True,
                    "claude-desktop": True,
                    "codex": True,
                    "gemini": False,
                    "opencode": True,
                    "pi": False,
                },
            )

    def test_running_process_guard_blocks_without_force(self) -> None:
        with mock.patch.object(craft, "is_cc_switch_running", return_value=True):
            with self.assertRaises(RuntimeError):
                craft.ensure_not_running(force=False)
            # --force overrides cleanly
            craft.ensure_not_running(force=True)

    def test_apply_codex_profile_preserves_toml_and_writes_native_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "cc-switch.db"
            make_test_db(db)
            settings = root / "settings.json"
            settings.write_text(json.dumps({"visibleApps": {"codex": True}}), encoding="utf-8")
            toml_path = root / "config.toml"
            toml_path.write_text(
                'notify = ["echo", "done"]\nmodel = "old-model"\n\n[mcp_servers.demo]\ncommand = "demo"\n',
                encoding="utf-8",
            )
            profile = json.loads((REPO_ROOT / "profile.example.json").read_text(encoding="utf-8"))

            pid, count = craft.apply_codex_profile(
                profile,
                api_key="test-key-value",
                db_path=db,
                settings_path=settings,
                codex_toml_path=toml_path,
            )
            self.assertEqual(count, 3)

            # Verify DB parity: safe meta, native modelCatalog, official names, active flag
            conn = sqlite3.connect(str(db))
            row = conn.execute(
                "SELECT settings_config, meta, is_current FROM providers WHERE id = ?", (pid,)
            ).fetchone()
            official_active = conn.execute(
                "SELECT is_current FROM providers WHERE id = 'codex-official'"
            ).fetchone()[0]
            conn.close()

            self.assertEqual(official_active, 0)
            self.assertEqual(row[2], 1)
            self.assertEqual(craft.validate_provider_meta(row[1]), [])
            sc = json.loads(row[0])
            self.assertEqual(sc["modelCatalog"]["discount-gpt-6.3-astra"]["displayName"], "GPT-6.3 Astra")
            self.assertEqual(sc["modelCatalog"]["discount-gemini-4-neon"]["contextWindow"], 1000000)

            # Verify existing TOML sections preserved and token inside [model_providers.custom]
            merged = toml_path.read_text(encoding="utf-8")
            self.assertIn('[mcp_servers.demo]', merged)
            self.assertIn('notify = ["echo", "done"]', merged)
            self.assertIn('requires_openai_auth = false', merged)
            self.assertIn('[model_providers.custom]', merged)
            self.assertEqual(craft.run_doctor(settings, db, toml_path), [])

    def test_negative_controls_catch_broken_meta_toplevel_token_and_fake_ip(self) -> None:
        # 1. Incomplete usage_script missing 'language' and 'code'
        issues = craft.validate_provider_meta(json.dumps({"usage_script": {"enabled": False}}))
        self.assertTrue(any("language" in i for i in issues))

        # 2. Top-level experimental_bearer_token flagged by doctor
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = root / "settings.json"
            settings.write_text(json.dumps({"visibleApps": {"codex": True}}), encoding="utf-8")
            db = root / "cc-switch.db"
            make_test_db(db)
            bad_toml = root / "config.toml"
            bad_toml.write_text('experimental_bearer_token = "bad"\n[model_providers.custom]\n', encoding="utf-8")
            problems = craft.run_doctor(settings, db, bad_toml)
            self.assertTrue(any("top-level experimental_bearer_token" in p for p in problems))

        # 3. Fake-IP detection (198.18.0.0/15)
        self.assertTrue(craft.is_fake_ip("198.18.0.42"))
        self.assertFalse(craft.is_fake_ip("93.184.216.34"))

    def test_repo_contains_zero_secrets_or_personal_paths(self) -> None:
        forbidden = [
            re.compile(r"sk-[A-Za-z0-9]{16,}"),
            re.compile(r"/Users/[a-zA-Z0-9_.-]+/"),
            re.compile(r"[A-Za-z0-9._%+-]+@gmail\.com"),
        ]
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pat in forbidden:
                self.assertIsNone(
                    pat.search(text),
                    f"Forbidden pattern {pat.pattern} found in {path.relative_to(REPO_ROOT)}",
                )


if __name__ == "__main__":
    unittest.main()
