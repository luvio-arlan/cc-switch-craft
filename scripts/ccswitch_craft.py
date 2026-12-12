#!/usr/bin/env python3
"""cc-switch-craft: Zero-dep CLI for clean CC Switch & Codex custom gateway tuning.

Core invariants enforced:
1. Never mutate CC Switch state while CC Switch is running (prevents overwrite-on-exit).
2. Never write incomplete `usage_script` objects into `providers.meta` (prevents Rust serde errors).
3. Always place `experimental_bearer_token` inside `[model_providers.<name>]`, never top-level,
   and leave `~/.codex/auth.json` untouched.
4. Populate CC Switch's native `settings_config.modelCatalog` using clean official display names
   so switching between custom gateways and official accounts stays unified in CC Switch.
5. Never print or leak API keys in stdout, stderr, or error messages.
"""

from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_KEEP_APPS = ["claude", "claude-desktop", "codex", "opencode"]
DEFAULT_REASONING_LEVELS = ["low", "medium", "high", "xhigh"]


def default_paths() -> Dict[str, Path]:
    home = Path.home()
    return {
        "settings": home / ".cc-switch" / "settings.json",
        "db": home / ".cc-switch" / "cc-switch.db",
        "codex_toml": home / ".codex" / "config.toml",
        "codex_cache": home / ".codex" / "models_cache.json",
    }


def is_cc_switch_running() -> bool:
    """Detect whether the CC Switch desktop binary is currently running."""
    try:
        proc = subprocess.run(
            ["pgrep", "-f", "/CC Switch.app/Contents/MacOS/cc-switch"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return proc.returncode == 0
    except FileNotFoundError:
        return False


def ensure_not_running(force: bool) -> None:
    if not force and is_cc_switch_running():
        raise RuntimeError(
            "CC Switch is currently running. Quit it completely (Cmd+Q) first so it does not "
            "overwrite settings.json or cc-switch.db on exit (or pass --force to override)."
        )


def validate_provider_meta(meta_raw: str) -> List[str]:
    """Check a provider's meta JSON for known CC Switch Rust serde pitfalls."""
    issues: List[str] = []
    if not meta_raw or not meta_raw.strip():
        return issues
    try:
        meta = json.loads(meta_raw)
    except json.JSONDecodeError as exc:
        return [f"invalid meta JSON: {exc}"]
    if not isinstance(meta, dict):
        return ["meta must be a JSON object"]
    us = meta.get("usage_script")
    if isinstance(us, dict):
        for required in ("enabled", "language", "code"):
            if required not in us:
                issues.append(
                    f"meta.usage_script missing required field '{required}' "
                    "(causes CC Switch parse failure; omit usage_script when unused)"
                )
    return issues


def build_native_model_catalog(models: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Build CC Switch's native `settings_config.modelCatalog` mapping."""
    catalog: Dict[str, Dict[str, Any]] = {}
    for item in models:
        slug = str(item["id"]).strip()
        if not slug:
            raise ValueError("Model entry is missing non-empty 'id'")
        display_name = str(item.get("display_name") or slug).strip()
        catalog[slug] = {
            "displayName": display_name,
            "contextWindow": int(item.get("context_window", 272000)),
            "supportsParallelToolCalls": bool(item.get("supports_parallel_tool_calls", True)),
            "inputModalities": list(item.get("input_modalities", ["text", "image"])),
            "reasoningLevels": list(item.get("reasoning_levels", DEFAULT_REASONING_LEVELS)),
            "defaultReasoningLevel": str(item.get("default_reasoning_level", "high")),
        }
    return catalog


def build_codex_provider_toml(
    *,
    base_url: str,
    model: str,
    api_key: str,
    reasoning_effort: str = "high",
    requires_openai_auth: bool = False,
    provider_key: str = "custom",
) -> str:
    req_auth = "true" if requires_openai_auth else "false"
    return (
        f'model_provider = "{provider_key}"\n'
        f'model = "{model}"\n'
        f'model_reasoning_effort = "{reasoning_effort}"\n\n'
        f"[model_providers.{provider_key}]\n"
        f'name = "{provider_key}"\n'
        f'base_url = "{base_url}"\n'
        f'wire_api = "responses"\n'
        f"requires_openai_auth = {req_auth}\n"
        f'experimental_bearer_token = "{api_key}"\n'
    )


def merge_codex_config_toml(
    existing_toml: str,
    *,
    base_url: str,
    model: str,
    api_key: str,
    reasoning_effort: str = "high",
    requires_openai_auth: bool = False,
    provider_key: str = "custom",
    model_catalog_json: Optional[Path] = None,
) -> str:
    """Update Codex config.toml in-place while preserving plugins, MCP servers, and projects."""
    text = existing_toml
    section_pat = rf"\n?\[model_providers\.{re.escape(provider_key)}\][\s\S]*?(?=\n\[|\Z)"
    text = re.sub(section_pat, "", text)

    def upsert_top_key(src: str, key: str, value_literal: str) -> str:
        pat = rf"^{re.escape(key)}\s*=.*$"
        if re.search(pat, src, flags=re.M):
            return re.sub(pat, f"{key} = {value_literal}", src, count=1, flags=re.M)
        m = re.search(r"^\[", src, flags=re.M)
        if m:
            head = src[: m.start()].rstrip()
            tail = src[m.start() :]
            sep = "\n" if head else ""
            return f"{head}{sep}{key} = {value_literal}\n\n{tail}"
        return (src.rstrip() + ("\n" if src.strip() else "") + f"{key} = {value_literal}\n")

    text = upsert_top_key(text, "model_provider", json.dumps(provider_key))
    text = upsert_top_key(text, "model", json.dumps(model))
    text = upsert_top_key(text, "model_reasoning_effort", json.dumps(reasoning_effort))
    if model_catalog_json is not None:
        text = upsert_top_key(text, "model_catalog_json", json.dumps(str(model_catalog_json)))
    else:
        text = re.sub(r"^model_catalog_json\s*=.*\n?", "", text, flags=re.M)

    req_auth = "true" if requires_openai_auth else "false"
    provider_block = (
        f"\n[model_providers.{provider_key}]\n"
        f'name = "{provider_key}"\n'
        f'base_url = "{base_url}"\n'
        f'wire_api = "responses"\n'
        f"requires_openai_auth = {req_auth}\n"
        f'experimental_bearer_token = "{api_key}"\n'
    )

    first_section = re.search(r"^\[", text, flags=re.M)
    if first_section:
        idx = first_section.start()
        return text[:idx].rstrip() + "\n" + provider_block + "\n" + text[idx:]
    return text.rstrip() + "\n" + provider_block


def prune_sidebar(settings_path: Path, keep_apps: List[str]) -> Dict[str, bool]:
    """Keep only `keep_apps` visible in CC Switch's `visibleApps` map."""
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    visible = data.get("visibleApps")
    if not isinstance(visible, dict):
        visible = {}
    keep_set = {a.strip() for a in keep_apps if a.strip()}
    for app in list(visible.keys()):
        visible[app] = app in keep_set
    for app in keep_set:
        visible[app] = True
    data["visibleApps"] = visible
    settings_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return visible


def write_standalone_catalog(
    catalog_path: Path, models: List[Dict[str, Any]], models_cache_path: Optional[Path] = None
) -> int:
    """Write a Codex-compatible model_catalog_json file (reusing models_cache template if available)."""
    template: Dict[str, Any] = {
        "shell_type": "shell_command",
        "visibility": "list",
        "supported_in_api": True,
        "input_modalities": ["text", "image"],
    }
    if models_cache_path and models_cache_path.exists():
        try:
            cache = json.loads(models_cache_path.read_text(encoding="utf-8"))
            if isinstance(cache.get("models"), list) and cache["models"]:
                template = copy.deepcopy(cache["models"][0])
                template.pop("upgrade", None)
                template.pop("availability_nux", None)
        except Exception:
            pass

    entries: List[Dict[str, Any]] = []
    for idx, item in enumerate(models):
        entry = copy.deepcopy(template)
        entry["slug"] = str(item["id"]).strip()
        entry["display_name"] = str(item.get("display_name") or item["id"]).strip()
        entry["description"] = f"{entry['display_name']} via custom gateway"
        entry["visibility"] = "list"
        entry["supported_in_api"] = True
        entry["priority"] = idx
        entry["default_reasoning_level"] = str(item.get("default_reasoning_level", "high"))
        if "context_window" in item:
            entry["context_window"] = int(item["context_window"])
            entry["max_context_window"] = int(item["context_window"])
        entries.append(entry)

    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(
        json.dumps({"models": entries}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return len(entries)


def apply_codex_profile(
    profile: Dict[str, Any],
    *,
    api_key: str,
    db_path: Path,
    settings_path: Path,
    codex_toml_path: Path,
    standalone_catalog_path: Optional[Path] = None,
    models_cache_path: Optional[Path] = None,
) -> Tuple[str, int]:
    """Upsert custom direct Codex provider in CC Switch DB + sync settings.json + config.toml."""
    codex_cfg = profile["codex"]
    provider_name = str(codex_cfg["provider_name"]).strip()
    website_url = str(codex_cfg.get("website_url", "")).strip()
    base_url = str(codex_cfg["base_url"]).strip()
    default_model = str(codex_cfg["default_model"]).strip()
    reasoning_effort = str(codex_cfg.get("reasoning_effort", "high")).strip()
    requires_openai_auth = bool(codex_cfg.get("requires_openai_auth", False))
    models = list(codex_cfg.get("models", []))
    if not models:
        models = [{"id": default_model, "display_name": default_model}]

    native_catalog = build_native_model_catalog(models)
    card_toml = build_codex_provider_toml(
        base_url=base_url,
        model=default_model,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        requires_openai_auth=requires_openai_auth,
    )
    settings_config = {
        "auth": {},
        "config": card_toml,
        "modelCatalog": native_catalog,
    }
    safe_meta = json.dumps({"commonConfigEnabled": True})

    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        existing = cur.execute(
            "SELECT id FROM providers WHERE app_type = 'codex' AND name = ?",
            (provider_name,),
        ).fetchone()
        cur.execute("UPDATE providers SET is_current = 0 WHERE app_type = 'codex'")
        if existing:
            provider_id = existing[0]
            cur.execute(
                """UPDATE providers
                   SET settings_config = ?, website_url = ?, category = 'custom',
                       meta = ?, is_current = 1
                   WHERE id = ?""",
                (
                    json.dumps(settings_config, ensure_ascii=False),
                    website_url or None,
                    safe_meta,
                    provider_id,
                ),
            )
        else:
            provider_id = str(uuid.uuid4())
            cur.execute(
                """INSERT INTO providers
                   (id, app_type, name, settings_config, website_url, category,
                    created_at, sort_index, notes, meta, is_current, in_failover_queue)
                   VALUES (?, 'codex', ?, ?, ?, 'custom', ?, 0, ?, ?, 1, 0)""",
                (
                    provider_id,
                    provider_name,
                    json.dumps(settings_config, ensure_ascii=False),
                    website_url or None,
                    int(time.time() * 1000),
                    "Direct custom gateway managed via cc-switch-craft",
                    safe_meta,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    if settings_path.exists():
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        settings["currentProviderCodex"] = provider_id
        settings_path.write_text(
            json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    if standalone_catalog_path is not None:
        write_standalone_catalog(standalone_catalog_path, models, models_cache_path)

    existing_toml = codex_toml_path.read_text(encoding="utf-8") if codex_toml_path.exists() else ""
    merged = merge_codex_config_toml(
        existing_toml,
        base_url=base_url,
        model=default_model,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        requires_openai_auth=requires_openai_auth,
        model_catalog_json=standalone_catalog_path,
    )
    codex_toml_path.parent.mkdir(parents=True, exist_ok=True)
    codex_toml_path.write_text(merged, encoding="utf-8")
    return provider_id, len(native_catalog)


def is_fake_ip(ip_str: str) -> bool:
    """Detect Clash/Mihomo TUN Fake-IP (198.18.0.0/15 RFC 2544 benchmark range)."""
    try:
        addr = ipaddress.ip_address(ip_str)
        return addr in ipaddress.ip_network("198.18.0.0/15")
    except ValueError:
        return False


def run_doctor(settings_path: Path, db_path: Path, codex_toml_path: Path) -> List[str]:
    """Run non-destructive health checks across CC Switch and Codex configs."""
    problems: List[str] = []

    if settings_path.exists():
        try:
            s = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(s.get("visibleApps"), dict):
                problems.append("settings.json missing visibleApps object")
        except json.JSONDecodeError as exc:
            problems.append(f"settings.json invalid JSON: {exc}")
    else:
        problems.append(f"settings.json not found at {settings_path}")

    if db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for pid, name, app_type, meta in conn.execute(
                "SELECT id, name, app_type, meta FROM providers"
            ):
                for issue in validate_provider_meta(meta or ""):
                    problems.append(f"DB provider {app_type}/{name} ({pid}): {issue}")
        finally:
            conn.close()

    if codex_toml_path.exists():
        toml_text = codex_toml_path.read_text(encoding="utf-8")
        top_part = re.split(r"^\[", toml_text, maxsplit=1, flags=re.M)[0]
        if re.search(r"^experimental_bearer_token\s*=", top_part, flags=re.M):
            problems.append(
                "config.toml has top-level experimental_bearer_token "
                "(Codex ignores it; move inside [model_providers.<name>])"
            )
        m_url = re.search(r'^base_url\s*=\s*"([^"]+)"', toml_text, flags=re.M)
        if m_url:
            host = urllib.parse.urlparse(m_url.group(1)).hostname
            if host and host != "api.example.com":
                try:
                    ip = socket.gethostbyname(host)
                    if is_fake_ip(ip):
                        problems.append(
                            f"DNS for {host} resolved to Fake-IP {ip}; add DIRECT & fake-ip-filter bypass"
                        )
                except OSError:
                    pass

    return problems


def resolve_api_key(profile: Dict[str, Any], cli_key: Optional[str]) -> str:
    if cli_key:
        return cli_key.strip()
    env_name = str(profile.get("codex", {}).get("api_key_env", "CUSTOM_GATEWAY_API_KEY")).strip()
    val = os.environ.get(env_name, "").strip()
    if not val:
        raise RuntimeError(
            f"API key not provided. Export {env_name} in your shell or pass --api-key."
        )
    return val


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ccswitch_craft",
        description="Universal CC Switch + Codex custom gateway tuner (zero secrets printed).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_side = sub.add_parser("sidebar", help="Prune CC Switch sidebar visibleApps")
    p_side.add_argument("--keep", nargs="+", default=DEFAULT_KEEP_APPS, help="App IDs to keep visible")
    p_side.add_argument("--settings", type=Path, help="Override settings.json path")
    p_side.add_argument("--force", action="store_true", help="Run even if CC Switch is running")

    p_codex = sub.add_parser("codex", help="Apply Codex custom direct gateway + native modelCatalog")
    p_codex.add_argument("--profile", type=Path, required=True, help="Path to local profile.json")
    p_codex.add_argument("--api-key", help="API key (prefer setting env var named in profile.api_key_env)")
    p_codex.add_argument("--standalone-catalog", type=Path, help="Optional standalone model_catalog_json path")
    p_codex.add_argument("--force", action="store_true", help="Run even if CC Switch is running")

    p_doc = sub.add_parser("doctor", help="Audit CC Switch DB meta, Codex TOML, and Fake-IP DNS")
    p_doc.add_argument("--settings", type=Path)
    p_doc.add_argument("--db", type=Path)
    p_doc.add_argument("--codex-toml", type=Path)

    args = parser.parse_args(argv)
    paths = default_paths()

    if args.cmd == "sidebar":
        ensure_not_running(args.force)
        target = args.settings or paths["settings"]
        visible = prune_sidebar(target, args.keep)
        shown = sorted(k for k, v in visible.items() if v)
        print(f"OK: updated {target} -> visible apps: {', '.join(shown)}")
        return 0

    if args.cmd == "codex":
        ensure_not_running(args.force)
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        api_key = resolve_api_key(profile, args.api_key)
        pid, count = apply_codex_profile(
            profile,
            api_key=api_key,
            db_path=paths["db"],
            settings_path=paths["settings"],
            codex_toml_path=paths["codex_toml"],
            standalone_catalog_path=args.standalone_catalog,
            models_cache_path=paths["codex_cache"],
        )
        print(f"OK: configured Codex direct provider ({pid}) with {count} catalog models.")
        print("Next: open CC Switch to verify, and restart Codex (Cmd+Q) to pick up model list.")
        return 0

    if args.cmd == "doctor":
        problems = run_doctor(
            args.settings or paths["settings"],
            args.db or paths["db"],
            args.codex_toml or paths["codex_toml"],
        )
        if problems:
            for p in problems:
                print(f"FAIL: {p}", file=sys.stderr)
            return 1
        print("OK: CC Switch settings, provider meta, Codex TOML, and DNS checks passed.")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
