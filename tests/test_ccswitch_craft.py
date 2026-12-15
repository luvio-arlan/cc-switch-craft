#!/usr/bin/env python3
"""Tiered proof suite (T0 / T1 / T2) for unified cc-switch-craft."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import ccswitch_craft as craft  # noqa: E402


def run_cli(argv: list[str], env_extra: dict[str, str] | None = None) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    old_env = os.environ.copy()
    try:
        if env_extra:
            os.environ.update(env_extra)
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            code = craft.main(argv)
        return code, stdout_buf.getvalue(), stderr_buf.getvalue()
    finally:
        os.environ.clear()
        os.environ.update(old_env)


def seed_ccswitch_db(db_path: Path, with_broken_usage_script: bool = True) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.execute(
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
    cur.execute(
        "INSERT INTO providers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("claude-official", "claude", "Claude Official", '{"env":{}}', None, "official", 1000, 0, None, "{}", 1, 0),
    )
    cur.execute(
        "INSERT INTO providers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("codex-official", "codex", "OpenAI Official", '{"auth":{},"config":""}', None, "official", 1000, 0, None, "{}", 1, 0),
    )
    if with_broken_usage_script:
        broken_meta = json.dumps(
            {
                "apiFormat": "anthropic",
                "usage_script": {
                    "enabled": True,
                    "language": "javascript",
                    "code": "({request:{url:'{{baseUrl}}/user/balance'}})",
                },
            }
        )
        cur.execute(
            "INSERT INTO providers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "existing-company-id",
                "claude",
                "Company (Discount Pool)",
                '{"env":{}}',
                None,
                "custom",
                1000,
                0,
                None,
                broken_meta,
                0,
                0,
            ),
        )
    conn.commit()
    conn.close()


class TestT0Primitives(unittest.TestCase):
    def test_url_normalization(self) -> None:
        self.assertEqual(
            craft.normalize_anthropic_base("https://gw.example.com/anthropic/v1/"),
            "https://gw.example.com/anthropic",
        )
        self.assertEqual(
            craft.normalize_anthropic_v1_base("https://gw.example.com/anthropic"),
            "https://gw.example.com/anthropic/v1",
        )
        self.assertEqual(
            craft.normalize_openai_v1_base("https://gw.example.com/openai/"),
            "https://gw.example.com/openai/v1",
        )
        self.assertEqual(
            craft.normalize_openai_v1_base("https://gw.example.com/openai/v1/"),
            "https://gw.example.com/openai/v1",
        )

    def test_six_role_mapping_and_upstream_override(self) -> None:
        self.assertEqual(craft.format_display_name("pool-claude-sonnet-5-5[1m]", "pool-"), "Claude Sonnet 5.5")
        self.assertEqual(craft.format_display_name("claude-opus-5-5"), "Claude Opus 5.5")
        self.assertEqual(craft.format_display_name("gemini-4-neon"), "Gemini 4 Neon")
        self.assertEqual(craft.format_display_name("gemini-4-hydrogen"), "Gemini 4 Hydrogen")
        self.assertEqual(craft.format_display_name("glm-5.4"), "GLM 5.4")
        self.assertEqual(craft.format_display_name("gpt-6.3-astra"), "GPT 6.3 Astra")

        profile = craft.load_profile(REPO_ROOT / "profile.example.json")
        disc = craft.build_claude_env(profile, "canary-key", "discount")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_SONNET_MODEL"], "pool-claude-sonnet-5-5[1m]")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_SONNET_MODEL_NAME"], "Claude Sonnet 5.5")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_OPUS_MODEL"], "pool-claude-opus-5-5[1m]")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_OPUS_MODEL_NAME"], "Claude Opus 5.5")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_FABLE_MODEL"], "pool-gemini-4-neon[1m]")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_FABLE_MODEL_NAME"], "Gemini 4 Neon")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "pool-gemini-4-hydrogen")
        self.assertEqual(disc["ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME"], "Gemini 4 Hydrogen")
        self.assertEqual(disc["CLAUDE_CODE_SUBAGENT_MODEL"], "pool-gemini-4-hydrogen[1m]")
        self.assertEqual(disc["ANTHROPIC_MODEL"], "pool-gemini-4-hydrogen[1m]")

        up = craft.build_claude_env(profile, "canary-key", "upstream")
        self.assertEqual(up["ANTHROPIC_DEFAULT_FABLE_MODEL"], "claude-opus-5-5[1m]")
        self.assertEqual(up["ANTHROPIC_DEFAULT_FABLE_MODEL_NAME"], "Claude Opus 5.5")
        self.assertEqual(up["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "gemini-4-hydrogen")
        self.assertEqual(up["ANTHROPIC_MODEL"], "gemini-4-hydrogen[1m]")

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
            craft.ensure_not_running(force=True)

    def test_fake_ip_and_semver_and_jsonc(self) -> None:
        self.assertTrue(craft.is_fake_ip("198.18.0.42"))
        self.assertTrue(craft.is_fake_ip("198.19.255.1"))
        self.assertFalse(craft.is_fake_ip("1.1.1.1"))
        self.assertEqual(craft.parse_semver("claude-shield-core 5.1.19"), (5, 1, 19))
        self.assertIsNone(craft.parse_semver("unknown"))

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            p.write_text('{\n  // comment\n  "url": "https://a.example.com//x",\n  "a": 1,\n}\n', encoding="utf-8")
            parsed = craft.load_jsonc(p)
            self.assertEqual(parsed["url"], "https://a.example.com//x")
            self.assertEqual(parsed["a"], 1)


class TestT1EndToEndParity(unittest.TestCase):
    def test_apply_codex_profile_preserves_toml_and_writes_native_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "cc-switch.db"
            seed_ccswitch_db(db, with_broken_usage_script=False)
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
            self.assertEqual(sc["modelCatalog"]["pool-gpt-6.3-astra"]["displayName"], "GPT-6.3 Astra")
            self.assertEqual(sc["modelCatalog"]["pool-gemini-4-neon"]["contextWindow"], 1000000)

            merged = toml_path.read_text(encoding="utf-8")
            self.assertIn("[mcp_servers.demo]", merged)
            self.assertIn('notify = ["echo", "done"]', merged)
            self.assertIn("requires_openai_auth = false", merged)
            self.assertIn("[model_providers.custom]", merged)
            self.assertEqual(craft.run_doctor(settings, db, toml_path), [])

    def test_init_apply_switch_doctor_end_to_end(self) -> None:
        secret = "CANARY_SECRET_TOKEN_987654321"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            official_settings = home / ".claude" / "settings.json"
            official_settings.parent.mkdir(parents=True)
            official_orig = '{"env":{"HTTPS_PROXY":"http://127.0.0.1:17897"}}\n'
            official_settings.write_text(official_orig, encoding="utf-8")

            # Seed ~/.claude.json with an existing trusted project for --sync-trust verification
            (home / ".claude.json").write_text(
                json.dumps({"projects": {"/tmp/existing-proj": {"hasTrustDialogAccepted": True}}}),
                encoding="utf-8",
            )

            seed_ccswitch_db(home / ".cc-switch" / "cc-switch.db", with_broken_usage_script=True)
            (home / ".cc-switch" / "settings.json").write_text('{"language":"zh"}\n', encoding="utf-8")

            vsc_settings = craft.default_vscode_settings_path(home)
            vsc_settings.parent.mkdir(parents=True, exist_ok=True)
            vsc_settings.write_text(
                json.dumps(
                    {
                        "workbench.colorTheme": "Light",
                        "claudeCode.environmentVariables": [{"name": "KEEP_ME", "value": "1"}],
                    }
                ),
                encoding="utf-8",
            )

            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True, exist_ok=True)
            codex_cfg.write_text('model = "old"\n\n[mcp_servers.demo]\ncommand = "demo"\n', encoding="utf-8")
            codex_auth = home / ".codex" / "auth.json"
            codex_auth.write_text('{"auth_mode":"chatgpt"}\n', encoding="utf-8")

            profile_path = home / ".config" / "cc-switch-craft" / "profile.json"
            code, out, err = run_cli(
                [
                    "init",
                    "--home",
                    str(home),
                    "--output",
                    str(profile_path),
                    "--non-interactive",
                    "--anthropic-url",
                    "https://gw.example.com/anthropic/v1",
                    "--openai-url",
                    "https://gw.example.com/openai",
                    "--discount-prefix",
                    "pool-",
                ]
            )
            self.assertEqual(code, 0, err)
            self.assertTrue(profile_path.exists())

            # Dry-run writes nothing and leaks no secret
            code, out, err = run_cli(
                ["apply", "--home", str(home), "--profile", str(profile_path), "--targets", "all", "--dry-run"],
                env_extra={"CUSTOM_GATEWAY_API_KEY": secret},
            )
            self.assertEqual(code, 0, err)
            self.assertNotIn(secret, out + err)
            self.assertFalse((home / ".claude-ccswitch").exists())

            # Live apply across all targets with --sync-trust and --seed-home-trust
            code, out, err = run_cli(
                [
                    "apply",
                    "--home",
                    str(home),
                    "--profile",
                    str(profile_path),
                    "--targets",
                    "all",
                    "--sync-trust",
                    "--seed-home-trust",
                ],
                env_extra={"CUSTOM_GATEWAY_API_KEY": secret},
            )
            self.assertEqual(code, 0, err)
            self.assertNotIn(secret, out + err)

            # Verify ~/.claude untouched
            self.assertEqual(official_settings.read_text(encoding="utf-8"), official_orig)

            # Verify isolated dir + permissions + synced trust entries
            iso_settings = home / ".claude-ccswitch" / "settings.json"
            iso_onboard = home / ".claude-ccswitch" / ".claude.json"
            self.assertTrue(iso_settings.exists())
            self.assertEqual(stat.S_IMODE(iso_settings.stat().st_mode), 0o600)
            iso_json = json.loads(iso_onboard.read_text(encoding="utf-8"))
            self.assertTrue(iso_json["hasCompletedOnboarding"])
            self.assertTrue(iso_json["projects"]["/tmp/existing-proj"]["hasTrustDialogAccepted"])
            self.assertTrue(iso_json["projects"][str(home.resolve())]["hasTrustDialogAccepted"])

            # Verify CC Switch DB disabled broken usage_script & wrote native Codex catalog
            conn = sqlite3.connect(str(home / ".cc-switch" / "cc-switch.db"))
            claude_rows = {
                name: (pid, is_cur, json.loads(meta or "{}"))
                for pid, name, is_cur, meta in conn.execute(
                    "SELECT id, name, is_current, meta FROM providers WHERE app_type='claude'"
                ).fetchall()
            }
            codex_rows = conn.execute(
                "SELECT name, settings_config, is_current FROM providers WHERE app_type='codex' AND is_current=1"
            ).fetchall()
            conn.close()
            self.assertEqual(claude_rows["Claude Official"][1], 0)
            self.assertEqual(claude_rows["Company (Discount Pool)"][1], 1)
            self.assertFalse(claude_rows["Company (Discount Pool)"][2]["usage_script"]["enabled"])
            self.assertEqual(claude_rows["Company (Upstream Fallback)"][1], 0)
            self.assertEqual(len(codex_rows), 1)
            self.assertIn("modelCatalog", json.loads(codex_rows[0][1]))

            # Verify VS Code settings
            vsc_data = json.loads(vsc_settings.read_text(encoding="utf-8"))
            env_map = {e["name"]: e["value"] for e in vsc_data["claudeCode.environmentVariables"]}
            self.assertEqual(env_map["KEEP_ME"], "1")
            self.assertEqual(Path(env_map["CLAUDE_CONFIG_DIR"]).resolve(), (home / ".claude-ccswitch").resolve())
            expected_wrapper = (home / ".claude-ccswitch" / "bin" / "claude-gateway-wrapper.sh").resolve()
            self.assertEqual(Path(vsc_data["claudeCode.claudeProcessWrapper"]).resolve(), expected_wrapper)
            self.assertTrue(expected_wrapper.exists())
            self.assertEqual(stat.S_IMODE(expected_wrapper.stat().st_mode), 0o700)
            self.assertTrue(vsc_data["claudeCode.disableLoginPrompt"])
            self.assertTrue(vsc_data["claudeCode.hideOnboarding"])
            self.assertEqual(vsc_data["window.restoreWindows"], "folders")

            # Verify OpenCode uses /v1
            oc_data = json.loads((home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(
                oc_data["provider"]["company"]["options"]["baseURL"],
                "https://gw.example.com/anthropic/v1",
            )
            self.assertIn("pool-claude-sonnet-5-5", oc_data["provider"]["company"]["models"])
            self.assertIn("claude-sonnet-5-5", oc_data["provider"]["company"]["models"])

            # Verify Codex kept mcp_servers and did not touch auth.json
            codex_text = codex_cfg.read_text(encoding="utf-8")
            self.assertIn("[mcp_servers.demo]", codex_text)
            self.assertIn('base_url = "https://gw.example.com/openai/v1"', codex_text)
            self.assertEqual(codex_auth.read_text(encoding="utf-8"), '{"auth_mode":"chatgpt"}\n')

            # Switch to upstream (reuses existing key without env var!)
            code, out, err = run_cli(["switch", "--home", str(home), "--profile", str(profile_path), "--tier", "upstream"])
            self.assertEqual(code, 0, err)
            self.assertNotIn(secret, out + err)
            iso_env = json.loads(iso_settings.read_text(encoding="utf-8"))["env"]
            self.assertEqual(iso_env["ANTHROPIC_DEFAULT_SONNET_MODEL"], "claude-sonnet-5-5[1m]")
            self.assertEqual(iso_env["ANTHROPIC_DEFAULT_FABLE_MODEL"], "claude-opus-5-5[1m]")

            # Offline doctor passes cleanly
            code, out, err = run_cli(["doctor", "--home", str(home), "--profile", str(profile_path), "--offline"])
            self.assertEqual(code, 0, out + err)
            self.assertNotIn(secret, out + err)
            self.assertTrue(json.loads(out)["ok"])


class TestT2SecurityAndNegativeControls(unittest.TestCase):
    def test_negative_controls_catch_broken_meta_toplevel_token_and_fake_ip(self) -> None:
        issues = craft.validate_provider_meta(json.dumps({"usage_script": {"enabled": False}}))
        self.assertTrue(any("language" in i for i in issues))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = root / "settings.json"
            settings.write_text(json.dumps({"visibleApps": {"codex": True}}), encoding="utf-8")
            db = root / "cc-switch.db"
            seed_ccswitch_db(db, with_broken_usage_script=False)
            bad_toml = root / "config.toml"
            bad_toml.write_text('experimental_bearer_token = "bad"\n[model_providers.custom]\n', encoding="utf-8")
            problems = craft.run_doctor(settings, db, bad_toml)
            self.assertTrue(any("top-level experimental_bearer_token" in p for p in problems))

        self.assertTrue(craft.is_fake_ip("198.18.0.42"))
        self.assertFalse(craft.is_fake_ip("93.184.216.34"))

    def test_refuses_official_claude_dir_negative_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            official = home / ".claude" / "settings.json"
            official.parent.mkdir(parents=True)
            official.write_text('{"env":{"PROTECTED":"1"}}\n', encoding="utf-8")

            profile = home / "profile.json"
            profile.write_text((REPO_ROOT / "profile.example.json").read_text(encoding="utf-8"), encoding="utf-8")

            code, _, err = run_cli(
                [
                    "apply",
                    "--home",
                    str(home),
                    "--profile",
                    str(profile),
                    "--isolated-claude-dir",
                    str(home / ".claude"),
                    "--targets",
                    "ccswitch",
                ],
                env_extra={"CUSTOM_GATEWAY_API_KEY": "secret-val"},
            )
            self.assertNotEqual(code, 0)
            self.assertIn("Refusing to write to official Claude directory", err)
            self.assertEqual(official.read_text(encoding="utf-8"), '{"env":{"PROTECTED":"1"}}\n')

    def test_refuses_home_as_default_workspace_negative_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            profile = home / "profile.json"
            profile.write_text((REPO_ROOT / "profile.example.json").read_text(encoding="utf-8"), encoding="utf-8")
            code, _, err = run_cli(
                [
                    "apply",
                    "--home",
                    str(home),
                    "--profile",
                    str(profile),
                    "--targets",
                    "vscode",
                    "--open-workspace",
                    str(home),
                    "--dry-run",
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertIn("Refusing to use $HOME as defaultWorkspace", err)

    def test_claude_shield_version_gate_negative_and_positive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            profile = home / "profile.json"
            profile.write_text((REPO_ROOT / "profile.example.json").read_text(encoding="utf-8"), encoding="utf-8")
            run_cli(
                ["apply", "--home", str(home), "--profile", str(profile), "--targets", "ccswitch"],
                env_extra={"CUSTOM_GATEWAY_API_KEY": "secret-val"},
            )

            shield_bin = home / ".local" / "bin" / "claude-shield-core"
            shield_bin.parent.mkdir(parents=True, exist_ok=True)
            shield_bin.write_text("#!/bin/sh\necho 'claude-shield-core 5.1.17'\n", encoding="utf-8")
            os.chmod(shield_bin, 0o755)
            code, out, _ = run_cli(["doctor", "--home", str(home), "--profile", str(profile), "--offline"])
            self.assertEqual(code, 1)
            report = json.loads(out)
            self.assertFalse(report["ok"])
            shield_check = next(c for c in report["checks"] if c["check"] == "claude_shield_version")
            self.assertFalse(shield_check["ok"])
            self.assertIn("SIGKILL", shield_check["detail"])

            shield_bin.write_text("#!/bin/sh\necho 'claude-shield-core 5.1.19'\n", encoding="utf-8")
            code, out, _ = run_cli(["doctor", "--home", str(home), "--profile", str(profile), "--offline"])
            self.assertEqual(code, 0, out)
            self.assertTrue(json.loads(out)["ok"])

    def test_l1_wrapper_blocks_home_settings_contamination_and_preserves_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            iso_dir = home / ".claude-ccswitch"
            project_dir = home / "my-project"
            project_dir.mkdir(parents=True)

            wrapper = iso_dir / "bin" / "claude-gateway-wrapper.sh"
            craft.atomic_write_text(wrapper, craft.render_vscode_wrapper(iso_dir), mode=0o700)

            fake_claude = home / "fake-claude.py"
            fake_claude.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "print(json.dumps({\n"
                "  'dir': os.environ.get('CLAUDE_CONFIG_DIR'),\n"
                "  'https_proxy': os.environ.get('HTTPS_PROXY'),\n"
                "  'all_proxy': os.environ.get('ALL_PROXY'),\n"
                "  'argv': sys.argv[1:],\n"
                "}))\n",
                encoding="utf-8",
            )
            os.chmod(fake_claude, 0o755)

            leaked_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "HTTPS_PROXY": "http://127.0.0.1:17897",
                "ALL_PROXY": "socks5h://127.0.0.1:17897",
                "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            }

            p_home = subprocess.run(
                [str(wrapper), str(fake_claude), "--setting-sources=user,project,local", "--prompt", "hello world"],
                cwd=str(home),
                env=leaked_env,
                capture_output=True,
                text=True,
                check=True,
            )
            res_home = json.loads(p_home.stdout)
            self.assertEqual(Path(res_home["dir"]).resolve(), iso_dir.resolve())
            self.assertIsNone(res_home["https_proxy"])
            self.assertIsNone(res_home["all_proxy"])
            self.assertEqual(res_home["argv"], ["--setting-sources=user", "--prompt", "hello world"])

            p_home2 = subprocess.run(
                [str(wrapper), str(fake_claude), "--setting-sources", "user,project,local", "--verbose"],
                cwd=str(home),
                env=leaked_env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(p_home2.stdout)["argv"], ["--setting-sources", "user", "--verbose"])

            p_proj = subprocess.run(
                [str(wrapper), str(fake_claude), "--setting-sources=user,project,local", "--prompt", "hi there"],
                cwd=str(project_dir),
                env=leaked_env,
                capture_output=True,
                text=True,
                check=True,
            )
            res_proj = json.loads(p_proj.stdout)
            self.assertEqual(Path(res_proj["dir"]).resolve(), iso_dir.resolve())
            self.assertIsNone(res_proj["https_proxy"])
            self.assertEqual(res_proj["argv"], ["--setting-sources=user,project,local", "--prompt", "hi there"])

    def test_vscode_shell_env_hook_migrates_legacy_block_and_isolates_only_vscode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            iso_dir = home / ".claude-ccswitch"
            legacy_app = home / "Applications" / "VS Code (Gateway).app"
            (legacy_app / "Contents" / "MacOS").mkdir(parents=True)
            (legacy_app / "Contents" / "MacOS" / "launch").write_text("#!/bin/sh\n", encoding="utf-8")

            # Seed legacy agent-gateway-kit block in .zshrc to verify seamless in-place migration
            rc = home / ".zshrc"
            rc.write_text(
                f"export FOO=1\n{craft.LEGACY_SHELL_BLOCK_START}\nexport OLD=1\n{craft.LEGACY_SHELL_BLOCK_END}\nexport BAR=2\n",
                encoding="utf-8",
            )

            updated = craft.install_vscode_shell_env_hook(home, iso_dir)
            self.assertTrue(updated)
            self.assertFalse(legacy_app.exists())
            self.assertEqual(list((home / "Applications").glob("*.app")), [])

            craft.install_vscode_shell_env_hook(home, iso_dir)
            content = rc.read_text(encoding="utf-8")
            self.assertNotIn(craft.LEGACY_SHELL_BLOCK_START, content)
            self.assertEqual(content.count(craft.VSCODE_SHELL_BLOCK_START), 1)
            self.assertIn("export FOO=1", content)
            self.assertIn("export BAR=2", content)
            subprocess.run(["sh", "-n", str(rc)], check=True)

            p_normal = subprocess.run(
                ["sh", "-c", f'. "{rc}" && printf "%s" "${{CLAUDE_CONFIG_DIR:-}}"'],
                env={"PATH": os.environ.get("PATH", ""), "HOME": str(home)},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(p_normal.stdout, "")

            p_vsc = subprocess.run(
                ["sh", "-c", f'. "{rc}" && printf "%s" "${{CLAUDE_CONFIG_DIR:-}}"'],
                env={"PATH": os.environ.get("PATH", ""), "HOME": str(home), "VSCODE_RESOLVING_ENVIRONMENT": "1"},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(Path(p_vsc.stdout).resolve(), iso_dir.resolve())

    def test_repo_contains_zero_secrets_or_personal_paths(self) -> None:
        forbidden = [
            re.compile(r"sk-[A-Za-z0-9]{16,}"),
            re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"),
            re.compile(r"gh[po]_[A-Za-z0-9]{20,}"),
            re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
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
