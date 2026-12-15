#!/usr/bin/env python3
"""cc-switch-craft: Zero-dep multi-tool AI gateway, isolation & CC Switch tuning CLI.

Supports:
  - init    : Generate a local (gitignored) unified gateway profile JSON
  - sidebar : Prune CC Switch sidebar visibleApps (blocks while CC Switch is running)
  - apply   : Apply gateway config to CC Switch + isolated Claude dir, VS Code, OpenCode, Codex
  - codex   : Apply direct Codex provider + native CC Switch modelCatalog
  - switch  : Instant toggle between discount pool and upstream fallback tiers
  - doctor  : Read-only isolation, DB meta, Codex TOML, Claude Shield, Fake-IP & /v1/models checks

Core invariants enforced:
  1. Never mutate ~/.claude/ (L1 hard boundary — reserves it for Claude Desktop / personal auth).
  2. Never mutate live CC Switch state while CC Switch is running (prevents overwrite-on-exit).
  3. Never write incomplete `usage_script` objects into `providers.meta` (prevents Rust serde errors).
  4. Always place `experimental_bearer_token` inside `[model_providers.<name>]`, leaving `~/.codex/auth.json` untouched.
  5. Never print or leak API keys in stdout, stderr, dry-run output, or error messages.
"""

from __future__ import annotations

import argparse
import copy
import getpass
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PLACEHOLDER_KEYS = {"", "xxx", "your-api-key", "replace-me", "sk-xxx"}
FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
DEFAULT_KEEP_APPS = ["claude", "claude-desktop", "codex", "opencode"]
DEFAULT_REASONING_LEVELS = ["low", "medium", "high", "xhigh"]
DEFAULT_ISOLATED_DIR = "~/.claude-ccswitch"
DEFAULT_API_KEY_ENV = "CUSTOM_GATEWAY_API_KEY"
DEFAULT_CONTEXT_1M_ROLES = ("sonnet", "opus", "fable", "subagent", "default")
MIN_CLAUDE_SHIELD_VERSION = (5, 1, 18)
UPPERCASE_MODEL_TOKENS = {"gpt", "glm", "qwen", "ai", "api"}

VSCODE_SHELL_BLOCK_START = "# >>> cc-switch-craft (VS Code Extension Host isolation) >>>"
VSCODE_SHELL_BLOCK_END = "# <<< cc-switch-craft <<<"
LEGACY_SHELL_BLOCK_START = "# >>> agent-gateway-kit (VS Code Extension Host isolation) >>>"
LEGACY_SHELL_BLOCK_END = "# <<< agent-gateway-kit <<<"


# ---------------------------------------------------------------------------
# Paths, Process Guard, URL, Model & Safety Helpers (L1 Boundaries)
# ---------------------------------------------------------------------------

def default_paths(home: Optional[Path] = None) -> Dict[str, Path]:
    base = home if home is not None else Path.home()
    return {
        "settings": base / ".cc-switch" / "settings.json",
        "db": base / ".cc-switch" / "cc-switch.db",
        "codex_toml": base / ".codex" / "config.toml",
        "codex_cache": base / ".codex" / "models_cache.json",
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


def normalize_anthropic_base(url: str) -> str:
    """Anthropic base URL for Claude Code / CC Switch (NO trailing /v1)."""
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        raise ValueError("anthropicBaseUrl must not be empty")
    if cleaned.endswith("/v1"):
        cleaned = cleaned[:-3].rstrip("/")
    return cleaned


def normalize_anthropic_v1_base(url: str) -> str:
    """Anthropic base URL for OpenCode @ai-sdk/anthropic (WITH trailing /v1)."""
    return f"{normalize_anthropic_base(url)}/v1"


def normalize_openai_v1_base(url: str) -> str:
    """OpenAI-compatible base URL for Codex and /v1/models (WITH trailing /v1)."""
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        raise ValueError("openaiBaseUrl must not be empty")
    if not cleaned.endswith("/v1"):
        cleaned = f"{cleaned}/v1"
    return cleaned


def strip_context_suffix(model: str) -> str:
    return re.sub(r"\[[^\]]+\]$", "", model.strip())


def format_model_id(
    base_model: str,
    prefix: str = "",
    tier: str = "discount",
    context_suffix: str = "",
) -> str:
    """Build tier-specific model ID without double-prefixing or double-suffixing."""
    raw = strip_context_suffix(base_model)
    if prefix and raw.startswith(prefix):
        raw = raw[len(prefix):]
    model = f"{prefix}{raw}" if (tier == "discount" and prefix) else raw
    return f"{model}{context_suffix}" if context_suffix else model


def resolve_home(home_override: Optional[str] = None) -> Path:
    return Path(home_override).expanduser().resolve() if home_override else Path.home().resolve()


def expand_under_home(raw_path: str, home: Path) -> Path:
    if raw_path.startswith("~/"):
        return (home / raw_path[2:]).resolve()
    if raw_path == "~":
        return home.resolve()
    return Path(raw_path).expanduser().resolve()


def assert_isolated_claude_dir(isolated_dir: Path, home: Path) -> Path:
    """L1 boundary: refuse to mutate ~/.claude or anything inside it."""
    official = (home / ".claude").resolve()
    target = isolated_dir.resolve()
    if target == official or official in target.parents:
        raise ValueError(
            f"Refusing to write to official Claude directory ({official}). "
            f"Use an isolated directory such as {home / '.claude-ccswitch'}."
        )
    return target


def build_no_proxy(profile: Dict[str, Any]) -> str:
    hosts: List[str] = ["localhost", "127.0.0.1", "::1"]
    for url_key in ("anthropicBaseUrl", "openaiBaseUrl"):
        raw_url = str(profile.get(url_key, "")).strip()
        if raw_url:
            parsed = urllib.parse.urlparse(raw_url)
            if parsed.hostname and parsed.hostname not in hosts:
                hosts.append(parsed.hostname)
    for domain in profile.get("noProxyDomains", []) or []:
        d = str(domain).strip()
        if d and d not in hosts:
            hosts.append(d)
    return ",".join(hosts)


def is_fake_ip(ip_str: str) -> bool:
    """Detect Clash/Mihomo TUN Fake-IP (198.18.0.0/15 RFC 2544 benchmark range)."""
    try:
        addr = ipaddress.ip_address(ip_str)
        return addr in FAKE_IP_NET
    except ValueError:
        return False


def parse_semver(text: str) -> Optional[Tuple[int, int, int]]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def mask_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            kl = k.lower()
            if any(tok in kl for tok in ("key", "token", "secret", "password")):
                out[k] = "xxx" if v else ""
            else:
                out[k] = mask_secrets(v)
        return out
    if isinstance(obj, list):
        return [mask_secrets(i) for i in obj]
    return obj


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


# ---------------------------------------------------------------------------
# File I/O Helpers (Backups, Atomic Writes, JSONC)
# ---------------------------------------------------------------------------

def load_jsonc(path: Path) -> Dict[str, Any]:
    """Load JSON or simple JSONC (line comments & trailing commas) safely."""
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError(f"{path} root must be a JSON object")
        return data
    except json.JSONDecodeError:
        cleaned_lines: List[str] = []
        for line in raw.splitlines():
            in_str = False
            escaped = False
            cut_idx: Optional[int] = None
            for i, ch in enumerate(line):
                if escaped:
                    escaped = False
                    continue
                if ch == "\\" and in_str:
                    escaped = True
                    continue
                if ch == '"':
                    in_str = not in_str
                elif not in_str and ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                    cut_idx = i
                    break
            cleaned_lines.append(line[:cut_idx] if cut_idx is not None else line)
        stripped = "\n".join(cleaned_lines)
        stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
        data = json.loads(stripped)
        if not isinstance(data, dict):
            raise ValueError(f"{path} root must be a JSON object")
        return data


def backup_file(path: Path, ts: int) -> Optional[Path]:
    if not path.exists():
        return None
    bak = path.with_name(f"{path.name}.bak.{ts}")
    shutil.copy2(path, bak)
    return bak


def atomic_write_text(path: Path, content: str, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, data: Dict[str, Any], mode: Optional[int] = None, indent: int = 2) -> None:
    text = json.dumps(data, indent=indent, ensure_ascii=False) + "\n"
    atomic_write_text(path, text, mode=mode)


def default_vscode_settings_path(home: Path) -> Path:
    if platform.system() == "Darwin":
        return home / "Library" / "Application Support" / "Code" / "User" / "settings.json"
    return home / ".config" / "Code" / "User" / "settings.json"


# ---------------------------------------------------------------------------
# Profile & API Key Resolution
# ---------------------------------------------------------------------------

def load_profile(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Profile not found: {path}")
    data = load_jsonc(path)
    required = ("anthropicBaseUrl", "openaiBaseUrl", "models")
    missing = [k for k in required if not data.get(k)]
    if missing:
        raise ValueError(f"Profile {path} is missing required keys: {', '.join(missing)}")
    models = data["models"]
    if not isinstance(models, dict) or not models.get("sonnet") or not models.get("opus"):
        raise ValueError("Profile 'models' must include at least 'sonnet' and 'opus'")
    return data


def read_existing_local_key(home: Path, isolated_dir: Path, provider_id: str) -> Optional[str]:
    """Silently reuse an existing locally configured key without ever printing it."""
    iso_settings = isolated_dir / "settings.json"
    if iso_settings.exists():
        try:
            d = load_jsonc(iso_settings)
            tok = str(d.get("env", {}).get("ANTHROPIC_AUTH_TOKEN", "")).strip()
            if tok and tok.lower() not in PLACEHOLDER_KEYS:
                return tok
        except Exception:
            pass
    opencode_cfg = home / ".config" / "opencode" / "opencode.json"
    if opencode_cfg.exists():
        try:
            d = load_jsonc(opencode_cfg)
            tok = str(
                d.get("provider", {}).get(provider_id, {}).get("options", {}).get("apiKey", "")
            ).strip()
            if tok and tok.lower() not in PLACEHOLDER_KEYS:
                return tok
        except Exception:
            pass
    return None


def resolve_api_key(
    profile: Dict[str, Any],
    cli_key: Optional[str] = None,
    *,
    home: Optional[Path] = None,
    isolated_dir: Optional[Path] = None,
    api_key_env: Optional[str] = None,
    api_key_stdin: bool = False,
    reuse_existing: bool = False,
    dry_run: bool = False,
    allow_missing: bool = False,
) -> Optional[str]:
    if cli_key and cli_key.strip() and cli_key.strip().lower() not in PLACEHOLDER_KEYS:
        return cli_key.strip()

    env_candidates = [
        api_key_env,
        profile.get("apiKeyEnv"),
        (profile.get("codex") or {}).get("api_key_env") if isinstance(profile.get("codex"), dict) else None,
        DEFAULT_API_KEY_ENV,
        "AGENT_GATEWAY_API_KEY",
    ]
    checked_envs: List[str] = []
    for candidate in env_candidates:
        name = str(candidate or "").strip()
        if not name or name in checked_envs:
            continue
        checked_envs.append(name)
        val = os.environ.get(name, "").strip()
        if val and val.lower() not in PLACEHOLDER_KEYS:
            return val

    if api_key_stdin:
        stdin_val = sys.stdin.readline().strip()
        if stdin_val and stdin_val.lower() not in PLACEHOLDER_KEYS:
            return stdin_val

    if reuse_existing and home is not None and isolated_dir is not None:
        reused = read_existing_local_key(home, isolated_dir, str(profile.get("providerId") or "company"))
        if reused:
            return reused

    if dry_run or allow_missing:
        return "xxx" if dry_run else None

    primary_env = checked_envs[0] if checked_envs else DEFAULT_API_KEY_ENV
    if sys.stdin.isatty():
        entered = getpass.getpass(f"Enter gateway API key (or set {primary_env}): ").strip()
        if entered and entered.lower() not in PLACEHOLDER_KEYS:
            return entered

    raise ValueError(
        f"Missing gateway API key. Export {primary_env}, pass --api-key-stdin, "
        f"or pass --reuse-existing-key."
    )


# ---------------------------------------------------------------------------
# Sidebar, Display Names, Claude 6-Role Env & CC Switch Native Model Catalog
# ---------------------------------------------------------------------------

def prune_sidebar(settings_path: Path, keep_apps: List[str]) -> Dict[str, bool]:
    """Keep only `keep_apps` visible in CC Switch's `visibleApps` map."""
    data = load_jsonc(settings_path)
    visible = data.get("visibleApps")
    if not isinstance(visible, dict):
        visible = {}
    keep_set = {a.strip() for a in keep_apps if a.strip()}
    for app in list(visible.keys()):
        visible[app] = app in keep_set
    for app in keep_set:
        visible[app] = True
    data["visibleApps"] = visible
    atomic_write_json(settings_path, data)
    return visible


def format_display_name(base_model: str, prefix: str = "") -> str:
    """Convert raw model slug to clean official Title-Case display name."""
    raw = strip_context_suffix(base_model)
    if prefix and raw.startswith(prefix):
        raw = raw[len(prefix):]
    tokens = [t for t in raw.split("-") if t]
    merged: List[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isdigit() and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            parts = [tok]
            while i + 1 < len(tokens) and tokens[i + 1].isdigit():
                i += 1
                parts.append(tokens[i])
            merged.append(".".join(parts))
        else:
            low = tok.lower()
            if low in UPPERCASE_MODEL_TOKENS:
                merged.append(low.upper())
            elif re.match(r"^\d", tok):
                merged.append(tok)
            else:
                merged.append(tok[:1].upper() + tok[1:])
        i += 1
    return " ".join(merged)


def resolve_role_model(profile: Dict[str, Any], role: str, tier: str) -> Tuple[str, str]:
    """Return (request_model_with_optional_1m, canonical_display_name) for a role."""
    prefix = str(profile.get("discountPrefix") or "")
    models = profile["models"]
    overrides = profile.get("upstreamOverrides") or {}
    display_overrides = profile.get("displayNames") or {}
    ctx_suffix = str(profile.get("contextSuffix") or "")
    roles_1m = {str(r).lower() for r in (profile.get("context1mRoles") or DEFAULT_CONTEXT_1M_ROLES)}

    fallback_map = {
        "fable": models.get("opus", models["sonnet"]),
        "haiku": models["sonnet"],
        "subagent": models.get("haiku", models["sonnet"]),
        "default": models.get("subagent", models["sonnet"]),
    }
    base = str(models.get(role) or fallback_map.get(role, models["sonnet"]))
    used_override = False
    if tier == "upstream" and isinstance(overrides, dict) and overrides.get(role):
        base = str(overrides[role])
        used_override = True

    if not used_override and isinstance(display_overrides, dict) and display_overrides.get(role):
        display = str(display_overrides[role]).strip()
    else:
        display = format_display_name(base, prefix)
    suffix = ctx_suffix if role in roles_1m else ""
    request_model = format_model_id(base, prefix, tier, suffix)
    return request_model, display


def build_claude_env(profile: Dict[str, Any], api_key: str, tier: str) -> Dict[str, str]:
    sonnet_req, sonnet_name = resolve_role_model(profile, "sonnet", tier)
    opus_req, opus_name = resolve_role_model(profile, "opus", tier)
    fable_req, fable_name = resolve_role_model(profile, "fable", tier)
    haiku_req, haiku_name = resolve_role_model(profile, "haiku", tier)
    subagent_req, _ = resolve_role_model(profile, "subagent", tier)
    default_req, _ = resolve_role_model(profile, "default", tier)

    env: Dict[str, str] = {
        "ANTHROPIC_BASE_URL": normalize_anthropic_base(profile["anthropicBaseUrl"]),
        "ANTHROPIC_AUTH_TOKEN": api_key,
        "ANTHROPIC_MODEL": default_req,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": sonnet_req,
        "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME": sonnet_name,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": opus_req,
        "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME": opus_name,
        "ANTHROPIC_DEFAULT_FABLE_MODEL": fable_req,
        "ANTHROPIC_DEFAULT_FABLE_MODEL_NAME": fable_name,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": haiku_req,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME": haiku_name,
        "CLAUDE_CODE_SUBAGENT_MODEL": subagent_req,
        "CLAUDE_CODE_AUTO_MODE_SERVER": "0",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(profile.get("autoCompactWindow", 1000000)),
        "ENABLE_TOOL_SEARCH": "true",
        "NO_PROXY": build_no_proxy(profile),
    }
    if profile.get("disableTelemetry", True):
        env.update(
            {
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_TELEMETRY": "1",
                "DISABLE_ERROR_REPORTING": "1",
                "DISABLE_GROWTHBOOK": "1",
                "DISABLE_AUTOUPDATER": "1",
            }
        )
    return env


def card_names(profile: Dict[str, Any]) -> Tuple[str, str]:
    base = str(profile.get("providerName") or "Gateway").strip()
    disc_lbl = str(profile.get("discountLabel") or "Discount Pool").strip()
    up_lbl = str(profile.get("upstreamLabel") or "Upstream Fallback").strip()
    return f"{base} ({disc_lbl})", f"{base} ({up_lbl})"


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

    atomic_write_json(catalog_path, {"models": entries})
    return len(entries)


# ---------------------------------------------------------------------------
# Target Appliers (Isolated Claude, CC Switch, VS Code, OpenCode, Codex)
# ---------------------------------------------------------------------------

def sync_claude_trust(
    isolated_dir: Path,
    home: Path,
    *,
    seed_home: bool = False,
    ts: int = 0,
    dry_run: bool = False,
) -> int:
    """Copy accepted project trust entries from ~/.claude.json into <isolated_dir>/.claude.json."""
    target = assert_isolated_claude_dir(isolated_dir, home)
    dst_path = target / ".claude.json"
    src_path = home / ".claude.json"

    dst_data = load_jsonc(dst_path) if dst_path.exists() else {}
    dst_projects = dst_data.setdefault("projects", {})
    if not isinstance(dst_projects, dict):
        dst_projects = {}
        dst_data["projects"] = dst_projects

    synced = 0
    if src_path.exists():
        try:
            src_data = load_jsonc(src_path)
            src_projects = src_data.get("projects", {})
            if isinstance(src_projects, dict):
                for proj_path, cfg in src_projects.items():
                    if isinstance(cfg, dict) and cfg.get("hasTrustDialogAccepted") is True:
                        entry = dst_projects.get(proj_path)
                        if not isinstance(entry, dict) or entry.get("hasTrustDialogAccepted") is not True:
                            new_entry = dict(entry) if isinstance(entry, dict) else {}
                            new_entry["hasTrustDialogAccepted"] = True
                            dst_projects[proj_path] = new_entry
                            synced += 1
        except Exception:
            pass

    if seed_home:
        home_key = str(home.resolve())
        entry = dst_projects.get(home_key)
        if not isinstance(entry, dict) or entry.get("hasTrustDialogAccepted") is not True:
            new_entry = dict(entry) if isinstance(entry, dict) else {}
            new_entry["hasTrustDialogAccepted"] = True
            dst_projects[home_key] = new_entry
            synced += 1

    if synced > 0 and not dry_run:
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o700)
        if ts:
            backup_file(dst_path, ts)
        atomic_write_json(dst_path, dst_data, mode=0o600)
    return synced


def apply_isolated_claude_dir(
    profile: Dict[str, Any],
    api_key: str,
    tier: str,
    isolated_dir: Path,
    home: Path,
    ts: int,
    dry_run: bool,
) -> Dict[str, Any]:
    target = assert_isolated_claude_dir(isolated_dir, home)
    settings_path = target / "settings.json"
    claude_json_path = target / ".claude.json"

    existing_settings = load_jsonc(settings_path) if settings_path.exists() else {}
    existing_settings["env"] = build_claude_env(profile, api_key, tier)

    existing_onboarding = load_jsonc(claude_json_path) if claude_json_path.exists() else {}
    existing_onboarding["hasCompletedOnboarding"] = True

    if not dry_run:
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o700)
        backup_file(settings_path, ts)
        atomic_write_json(settings_path, existing_settings, mode=0o600)
        atomic_write_json(claude_json_path, existing_onboarding, mode=0o600)

    return {
        "target": "isolated-claude-dir",
        "dir": str(target),
        "tier": tier,
        "settings": mask_secrets(existing_settings),
    }


def apply_ccswitch(
    profile: Dict[str, Any],
    api_key: str,
    tier: str,
    isolated_dir: Path,
    home: Path,
    ts: int,
    dry_run: bool,
) -> Dict[str, Any]:
    target_iso = assert_isolated_claude_dir(isolated_dir, home)
    iso_result = apply_isolated_claude_dir(profile, api_key, tier, target_iso, home, ts, dry_run)

    cc_dir = home / ".cc-switch"
    cc_settings_path = cc_dir / "settings.json"
    cc_db_path = cc_dir / "cc-switch.db"
    disc_name, up_name = card_names(profile)
    has_discount = bool(str(profile.get("discountPrefix") or "").strip())

    active_provider_id: Optional[str] = None
    db_updated = False

    if cc_db_path.exists():
        if not dry_run:
            backup_file(cc_db_path, ts)
            conn = sqlite3.connect(str(cc_db_path))
            try:
                cur = conn.cursor()
                tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "providers" in tables:
                    cols = {r[1] for r in cur.execute("PRAGMA table_info(providers)").fetchall()}
                    existing = cur.execute(
                        "SELECT id, name, meta FROM providers WHERE app_type='claude'"
                    ).fetchall()
                    by_name = {name: (pid, meta) for pid, name, meta in existing}
                    disable_balance = bool(profile.get("disableBalanceQuery", True))

                    def sanitize_meta(existing_meta: Optional[str]) -> str:
                        try:
                            meta_obj = json.loads(existing_meta) if existing_meta else {}
                            if not isinstance(meta_obj, dict):
                                meta_obj = {}
                        except json.JSONDecodeError:
                            meta_obj = {}
                        meta_obj.setdefault("apiFormat", "anthropic")
                        meta_obj.setdefault("commonConfigEnabled", True)
                        us = meta_obj.get("usage_script")
                        if isinstance(us, dict):
                            if not all(k in us for k in ("enabled", "language", "code")):
                                meta_obj.pop("usage_script", None)
                            elif disable_balance:
                                us["enabled"] = False
                        return json.dumps(meta_obj, ensure_ascii=False)

                    def upsert_card(card_name: str, card_tier: str, is_active: bool) -> str:
                        env_cfg = {"env": build_claude_env(profile, api_key, card_tier)}
                        cfg_json = json.dumps(env_cfg, ensure_ascii=False)
                        if card_name in by_name:
                            pid, old_meta = by_name[card_name]
                            if "meta" in cols:
                                cur.execute(
                                    "UPDATE providers SET settings_config=?, meta=?, is_current=? WHERE id=? AND app_type='claude'",
                                    (cfg_json, sanitize_meta(old_meta), 1 if is_active else 0, pid),
                                )
                            else:
                                cur.execute(
                                    "UPDATE providers SET settings_config=?, is_current=? WHERE id=? AND app_type='claude'",
                                    (cfg_json, 1 if is_active else 0, pid),
                                )
                            return pid
                        pid = str(uuid.uuid4())
                        default_meta = sanitize_meta(None)
                        insert_cols = ["id", "app_type", "name", "settings_config", "is_current"]
                        insert_vals: List[Any] = [pid, "claude", card_name, cfg_json, 1 if is_active else 0]
                        if "category" in cols:
                            insert_cols.append("category")
                            insert_vals.append("custom")
                        if "created_at" in cols:
                            insert_cols.append("created_at")
                            insert_vals.append(ts * 1000)
                        if "meta" in cols:
                            insert_cols.append("meta")
                            insert_vals.append(default_meta)
                        if "in_failover_queue" in cols:
                            insert_cols.append("in_failover_queue")
                            insert_vals.append(0)
                        placeholders = ",".join("?" for _ in insert_cols)
                        cur.execute(
                            f"INSERT INTO providers ({','.join(insert_cols)}) VALUES ({placeholders})",
                            insert_vals,
                        )
                        return pid

                    cur.execute("UPDATE providers SET is_current=0 WHERE app_type='claude'")
                    if has_discount:
                        disc_id = upsert_card(disc_name, "discount", tier == "discount")
                        up_id = upsert_card(up_name, "upstream", tier == "upstream")
                        active_provider_id = disc_id if tier == "discount" else up_id
                    else:
                        active_provider_id = upsert_card(up_name, "upstream", True)
                    conn.commit()
                    db_updated = True
            finally:
                conn.close()
        else:
            db_updated = True

    settings_updated = False
    if cc_dir.exists() or cc_settings_path.exists():
        cc_settings = load_jsonc(cc_settings_path) if cc_settings_path.exists() else {}
        cc_settings["claudeConfigDir"] = str(target_iso)
        cc_settings["enableClaudePluginIntegration"] = True
        if active_provider_id:
            cc_settings["currentProviderClaude"] = active_provider_id
        if not dry_run:
            backup_file(cc_settings_path, ts)
            atomic_write_json(cc_settings_path, cc_settings)
        settings_updated = True

    return {
        "target": "ccswitch",
        "isolatedDir": iso_result["dir"],
        "ccSwitchSettingsUpdated": settings_updated,
        "ccSwitchDbUpdated": db_updated,
        "cards": [disc_name, up_name] if has_discount else [up_name],
        "activeTier": tier,
    }


def render_vscode_wrapper(isolated_dir: Path) -> str:
    """Generate a zero-dep POSIX sh L1 isolation wrapper for claudeCode.claudeProcessWrapper."""
    escaped_dir = str(isolated_dir).replace("'", "'\"'\"'")
    return (
        "#!/usr/bin/env sh\n"
        "# Generated by cc-switch-craft — L1 isolation wrapper for VS Code claudeCode.claudeProcessWrapper.\n"
        "set -eu\n\n"
        f"export CLAUDE_CONFIG_DIR='{escaped_dir}'\n"
        "unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy\n\n"
        'if [ "$#" -lt 1 ]; then\n'
        '  echo "claude-gateway-wrapper: missing Claude executable argument" >&2\n'
        "  exit 2\n"
        "fi\n"
        'BIN="$1"\n'
        "shift\n\n"
        'CUR_DIR=$(pwd -P 2>/dev/null || pwd)\n'
        'HOME_DIR=$(CDPATH= cd -- "${HOME}" 2>/dev/null && pwd -P || printf \'%s\' "${HOME}")\n\n'
        'if [ "${CUR_DIR}" = "${HOME_DIR}" ]; then\n'
        '  n="$#"\n'
        "  replace_next=0\n"
        '  while [ "$n" -gt 0 ]; do\n'
        '    arg="$1"\n'
        "    shift\n"
        '    if [ "${replace_next}" -eq 1 ]; then\n'
        '      set -- "$@" "user"\n'
        "      replace_next=0\n"
        "    else\n"
        '      case "${arg}" in\n'
        "        --setting-sources=*)\n"
        '          set -- "$@" "--setting-sources=user"\n'
        "          ;;\n"
        "        --setting-sources)\n"
        '          set -- "$@" "--setting-sources"\n'
        "          replace_next=1\n"
        "          ;;\n"
        "        *)\n"
        '          set -- "$@" "${arg}"\n'
        "          ;;\n"
        "      esac\n"
        "    fi\n"
        '    n=$((n - 1))\n'
        "  done\n"
        "fi\n\n"
        'exec "${BIN}" "$@"\n'
    )


def render_vscode_shell_env_block(isolated_dir: Path) -> str:
    """Return a POSIX shell block that sets CLAUDE_CONFIG_DIR ONLY when VS Code resolves its launch env."""
    esc_iso = str(isolated_dir).replace("'", "'\"'\"'")
    return (
        f"{VSCODE_SHELL_BLOCK_START}\n"
        'if [ "${VSCODE_RESOLVING_ENVIRONMENT:-}" = "1" ]; then\n'
        f"  export CLAUDE_CONFIG_DIR='{esc_iso}'\n"
        "fi\n"
        f"{VSCODE_SHELL_BLOCK_END}\n"
    )


def _strip_block(text: str, start_marker: str, end_marker: str) -> Tuple[str, Optional[int]]:
    s = text.find(start_marker)
    e = text.find(end_marker)
    if s != -1 and e != -1 and e > s:
        after = e + len(end_marker)
        if after < len(text) and text[after] == "\n":
            after += 1
        return text[:s] + text[after:], s
    return text, None


def upsert_managed_shell_block(rc_path: Path, block: str) -> bool:
    """Idempotently insert or replace the managed block (migrating any legacy agent-gateway-kit block)."""
    existing = rc_path.read_text(encoding="utf-8") if rc_path.exists() else ""
    cleaned, legacy_pos = _strip_block(existing, LEGACY_SHELL_BLOCK_START, LEGACY_SHELL_BLOCK_END)
    cleaned, current_pos = _strip_block(cleaned, VSCODE_SHELL_BLOCK_START, VSCODE_SHELL_BLOCK_END)

    insert_at = current_pos if current_pos is not None else legacy_pos
    if insert_at is not None and insert_at <= len(cleaned):
        updated = cleaned[:insert_at] + block + cleaned[insert_at:]
    else:
        sep = "" if (not cleaned or cleaned.endswith("\n\n")) else ("\n" if cleaned.endswith("\n") else "\n\n")
        updated = cleaned + sep + block

    if updated == existing:
        return False
    atomic_write_text(rc_path, updated, mode=0o644)
    return True


def install_vscode_shell_env_hook(home: Path, isolated_dir: Path) -> List[Path]:
    """Inject CLAUDE_CONFIG_DIR into VS Code's Extension Host via VSCODE_RESOLVING_ENVIRONMENT=1."""
    block = render_vscode_shell_env_block(isolated_dir)
    targets: List[Path] = []
    shell_name = Path(os.environ.get("SHELL", "")).name
    if platform.system() == "Darwin" or shell_name == "zsh" or (home / ".zshrc").exists():
        targets.append(home / ".zshrc")
    if shell_name == "bash" or (home / ".bashrc").exists():
        targets.append(home / ".bashrc")
    if not targets:
        targets.append(home / ".zshrc")
    updated: List[Path] = []
    for rc in targets:
        upsert_managed_shell_block(rc, block)
        updated.append(rc)
    legacy_app = home / "Applications" / "VS Code (Gateway).app"
    if legacy_app.exists():
        shutil.rmtree(legacy_app, ignore_errors=True)
    return updated


def launch_vscode_workspace(workspace_dir: Path, isolated_dir: Path) -> bool:
    """Open workspace_dir in VS Code with CLAUDE_CONFIG_DIR injected into the Extension Host."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Darwin" and Path("/Applications/Visual Studio Code.app").exists():
        proc = subprocess.run(
            [
                "open",
                "--env",
                f"CLAUDE_CONFIG_DIR={isolated_dir}",
                "-a",
                "/Applications/Visual Studio Code.app",
                str(workspace_dir),
            ],
            capture_output=True,
            check=False,
        )
        return proc.returncode == 0
    code_cli = shutil.which("code")
    if code_cli:
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(isolated_dir)}
        for pvar in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env.pop(pvar, None)
        proc = subprocess.run([code_cli, str(workspace_dir)], env=env, capture_output=True, check=False)
        return proc.returncode == 0
    return False


def apply_vscode(
    isolated_dir: Path,
    home: Path,
    vscode_settings_override: Optional[str],
    ts: int,
    dry_run: bool,
    open_workspace: Optional[str] = None,
    sync_trust: bool = False,
    seed_home_trust: bool = False,
) -> Dict[str, Any]:
    target_iso = assert_isolated_claude_dir(isolated_dir, home)
    wrapper_path = target_iso / "bin" / "claude-gateway-wrapper.sh"
    vsc_path = (
        expand_under_home(vscode_settings_override, home)
        if vscode_settings_override
        else default_vscode_settings_path(home)
    )
    data = load_jsonc(vsc_path) if vsc_path.exists() else {}
    env_list = data.get("claudeCode.environmentVariables")
    if not isinstance(env_list, list):
        env_list = []
    filtered = [
        item
        for item in env_list
        if not (isinstance(item, dict) and item.get("name") == "CLAUDE_CONFIG_DIR")
    ]
    filtered.append({"name": "CLAUDE_CONFIG_DIR", "value": str(target_iso)})
    data["claudeCode.environmentVariables"] = filtered
    data["claudeCode.claudeProcessWrapper"] = str(wrapper_path)
    data["claudeCode.disableLoginPrompt"] = True
    data["claudeCode.hideOnboarding"] = True
    # Use "folders" so blank $HOME windows are not restored on launch (prevents trust-prompt loop).
    data.setdefault("window.restoreWindows", "folders")

    workspace_path: Optional[Path] = None
    workspace_opened = False
    shell_hooks: List[Path] = []
    if open_workspace:
        workspace_path = expand_under_home(open_workspace, home)
        if workspace_path == home.resolve():
            raise ValueError(
                "Refusing to use $HOME as defaultWorkspace; pick a dedicated subfolder (e.g. ~/workspace)."
            )

    synced_trust = 0
    if sync_trust or seed_home_trust:
        synced_trust = sync_claude_trust(
            target_iso, home, seed_home=seed_home_trust, ts=ts, dry_run=dry_run
        )

    if not dry_run:
        atomic_write_text(wrapper_path, render_vscode_wrapper(target_iso), mode=0o700)
        backup_file(vsc_path, ts)
        atomic_write_json(vsc_path, data, indent=4)
        shell_hooks = install_vscode_shell_env_hook(home, target_iso)
        if workspace_path is not None:
            workspace_opened = launch_vscode_workspace(workspace_path, target_iso)

    result: Dict[str, Any] = {
        "target": "vscode",
        "settingsPath": str(vsc_path),
        "CLAUDE_CONFIG_DIR": str(target_iso),
        "claudeProcessWrapper": str(wrapper_path),
        "disableLoginPrompt": True,
        "hideOnboarding": True,
        "restoreWindows": data["window.restoreWindows"],
    }
    if synced_trust:
        result["trustEntriesSynced"] = synced_trust
    if shell_hooks:
        result["shellEnvHooks"] = [str(p) for p in shell_hooks]
    if workspace_path is not None:
        result["defaultWorkspace"] = str(workspace_path)
        result["workspaceOpened"] = workspace_opened
    return result


def apply_opencode(
    profile: Dict[str, Any],
    api_key: str,
    tier: str,
    home: Path,
    ts: int,
    dry_run: bool,
) -> Dict[str, Any]:
    oc_path = home / ".config" / "opencode" / "opencode.json"
    data = load_jsonc(oc_path) if oc_path.exists() else {"$schema": "https://opencode.ai/config.json"}
    providers = data.setdefault("provider", {})
    if not isinstance(providers, dict):
        providers = {}
        data["provider"] = providers

    provider_id = str(profile.get("providerId") or "company").strip()
    prefix = str(profile.get("discountPrefix") or "")
    models_cfg = profile["models"]

    registered: Dict[str, Any] = {}
    unique_base_models: List[str] = []
    for role in ("sonnet", "opus", "fable", "haiku", "subagent", "default", "longContext", "fast"):
        m = models_cfg.get(role)
        if m:
            base = strip_context_suffix(str(m))
            if prefix and base.startswith(prefix):
                base = base[len(prefix):]
            if base not in unique_base_models:
                unique_base_models.append(base)

    for base in unique_base_models:
        pretty = format_display_name(base, prefix)
        spec = {
            "name": pretty,
            "limit": {"context": 1000000, "output": 128000},
            "modalities": {"input": ["text", "image", "pdf"], "output": ["text"]},
            "reasoning": True,
        }
        if prefix:
            disc_id = f"{prefix}{base}"
            registered[disc_id] = {**spec, "name": f"{pretty} ({profile.get('discountLabel', 'Discount')})"}
        registered[base] = spec

    providers[provider_id] = {
        "npm": "@ai-sdk/anthropic",
        "options": {
            "baseURL": normalize_anthropic_v1_base(profile["anthropicBaseUrl"]),
            "apiKey": api_key,
        },
        "models": registered,
    }
    default_sonnet = format_model_id(models_cfg["sonnet"], prefix, tier, "")
    data["model"] = f"{provider_id}/{default_sonnet}"

    if not dry_run:
        backup_file(oc_path, ts)
        atomic_write_json(oc_path, data, mode=0o600)

    return {
        "target": "opencode",
        "configPath": str(oc_path),
        "providerId": provider_id,
        "baseURL": normalize_anthropic_v1_base(profile["anthropicBaseUrl"]),
        "defaultModel": data["model"],
        "registeredModels": list(registered.keys()),
    }


def apply_codex_profile(
    profile: Dict[str, Any],
    *,
    api_key: str,
    db_path: Path,
    settings_path: Path,
    codex_toml_path: Path,
    standalone_catalog_path: Optional[Path] = None,
    models_cache_path: Optional[Path] = None,
    tier: str = "discount",
    ts: Optional[int] = None,
    dry_run: bool = False,
) -> Tuple[str, int]:
    """Upsert custom direct Codex provider in CC Switch DB (with native modelCatalog) + sync config.toml."""
    codex_cfg = profile.get("codex") if isinstance(profile.get("codex"), dict) else {}
    prefix = str(profile.get("discountPrefix") or "")
    models_map = profile.get("models") if isinstance(profile.get("models"), dict) else {}

    provider_name = str(
        codex_cfg.get("provider_name") or f"{profile.get('providerName', 'Custom Gateway')} (Direct)"
    ).strip()
    website_url = str(codex_cfg.get("website_url") or profile.get("websiteUrl") or "").strip()
    raw_base_url = str(codex_cfg.get("base_url") or profile.get("openaiBaseUrl") or "").strip()
    base_url = normalize_openai_v1_base(raw_base_url)

    if codex_cfg.get("default_model"):
        default_model = str(codex_cfg["default_model"]).strip()
    else:
        raw_default = str(models_map.get("codex") or models_map.get("sonnet") or "gpt-6.3-astra")
        default_model = format_model_id(raw_default, prefix, tier, "")

    reasoning_effort = str(codex_cfg.get("reasoning_effort", "high")).strip()
    requires_openai_auth = bool(codex_cfg.get("requires_openai_auth", False))
    provider_key = str(codex_cfg.get("provider_key", "custom")).strip() or "custom"
    models = list(codex_cfg.get("models", []))
    if not models:
        models = [{"id": default_model, "display_name": format_display_name(default_model, prefix)}]

    native_catalog = build_native_model_catalog(models)
    card_toml = build_codex_provider_toml(
        base_url=base_url,
        model=default_model,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        requires_openai_auth=requires_openai_auth,
        provider_key=provider_key,
    )
    settings_config = {
        "auth": {},
        "config": card_toml,
        "modelCatalog": native_catalog,
    }
    safe_meta = json.dumps({"commonConfigEnabled": True})
    provider_id = ""

    if db_path.exists() and not dry_run:
        if ts:
            backup_file(db_path, ts)
        conn = sqlite3.connect(str(db_path))
        try:
            cur = conn.cursor()
            tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "providers" in tables:
                cols = {r[1] for r in cur.execute("PRAGMA table_info(providers)").fetchall()}
                existing = cur.execute(
                    "SELECT id FROM providers WHERE app_type = 'codex' AND name = ?",
                    (provider_name,),
                ).fetchone()
                cur.execute("UPDATE providers SET is_current = 0 WHERE app_type = 'codex'")
                if existing:
                    provider_id = existing[0]
                    sets = ["settings_config = ?", "is_current = 1"]
                    vals: List[Any] = [json.dumps(settings_config, ensure_ascii=False)]
                    if "website_url" in cols:
                        sets.append("website_url = ?")
                        vals.append(website_url or None)
                    if "category" in cols:
                        sets.append("category = 'custom'")
                    if "meta" in cols:
                        sets.append("meta = ?")
                        vals.append(safe_meta)
                    vals.append(provider_id)
                    cur.execute(f"UPDATE providers SET {', '.join(sets)} WHERE id = ?", vals)
                else:
                    provider_id = str(uuid.uuid4())
                    insert_cols = ["id", "app_type", "name", "settings_config", "is_current"]
                    insert_vals: List[Any] = [
                        provider_id,
                        "codex",
                        provider_name,
                        json.dumps(settings_config, ensure_ascii=False),
                        1,
                    ]
                    if "website_url" in cols:
                        insert_cols.append("website_url")
                        insert_vals.append(website_url or None)
                    if "category" in cols:
                        insert_cols.append("category")
                        insert_vals.append("custom")
                    if "created_at" in cols:
                        insert_cols.append("created_at")
                        insert_vals.append(int(time.time() * 1000))
                    if "sort_index" in cols:
                        insert_cols.append("sort_index")
                        insert_vals.append(0)
                    if "notes" in cols:
                        insert_cols.append("notes")
                        insert_vals.append("Direct custom gateway managed via cc-switch-craft")
                    if "meta" in cols:
                        insert_cols.append("meta")
                        insert_vals.append(safe_meta)
                    if "in_failover_queue" in cols:
                        insert_cols.append("in_failover_queue")
                        insert_vals.append(0)
                    placeholders = ",".join("?" for _ in insert_cols)
                    cur.execute(
                        f"INSERT INTO providers ({','.join(insert_cols)}) VALUES ({placeholders})",
                        insert_vals,
                    )
                conn.commit()
        finally:
            conn.close()

    if provider_id and settings_path.exists() and not dry_run:
        settings = load_jsonc(settings_path)
        settings["currentProviderCodex"] = provider_id
        atomic_write_json(settings_path, settings)

    if standalone_catalog_path is not None and not dry_run:
        write_standalone_catalog(standalone_catalog_path, models, models_cache_path)

    existing_toml = codex_toml_path.read_text(encoding="utf-8") if codex_toml_path.exists() else ""
    merged = merge_codex_config_toml(
        existing_toml,
        base_url=base_url,
        model=default_model,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        requires_openai_auth=requires_openai_auth,
        provider_key=provider_key,
        model_catalog_json=standalone_catalog_path,
    )
    if not dry_run:
        if ts:
            backup_file(codex_toml_path, ts)
        atomic_write_text(codex_toml_path, merged, mode=0o600)
    return provider_id, len(native_catalog)


def apply_codex(
    profile: Dict[str, Any],
    api_key: str,
    tier: str,
    home: Path,
    ts: int,
    dry_run: bool,
) -> Dict[str, Any]:
    paths = default_paths(home)
    pid, catalog_count = apply_codex_profile(
        profile,
        api_key=api_key,
        db_path=paths["db"],
        settings_path=paths["settings"],
        codex_toml_path=paths["codex_toml"],
        models_cache_path=paths["codex_cache"],
        tier=tier,
        ts=ts,
        dry_run=dry_run,
    )
    codex_cfg = profile.get("codex") if isinstance(profile.get("codex"), dict) else {}
    base_url = normalize_openai_v1_base(str(codex_cfg.get("base_url") or profile["openaiBaseUrl"]))
    return {
        "target": "codex",
        "configPath": str(paths["codex_toml"]),
        "ccSwitchProviderId": pid or None,
        "baseUrl": base_url,
        "catalogModels": catalog_count,
        "authJsonUntouched": True,
    }


# ---------------------------------------------------------------------------
# Diagnostics (Doctor)
# ---------------------------------------------------------------------------

def run_doctor(settings_path: Path, db_path: Path, codex_toml_path: Path) -> List[str]:
    """Run lightweight non-destructive health checks across CC Switch and Codex configs."""
    problems: List[str] = []

    if settings_path.exists():
        try:
            s = load_jsonc(settings_path)
            if not isinstance(s.get("visibleApps"), dict):
                problems.append("settings.json missing visibleApps object")
        except (json.JSONDecodeError, ValueError) as exc:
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
            if host and host not in ("api.example.com", "gateway.example.com"):
                try:
                    ip = socket.gethostbyname(host)
                    if is_fake_ip(ip):
                        problems.append(
                            f"DNS for {host} resolved to Fake-IP {ip}; add DIRECT & fake-ip-filter bypass"
                        )
                except OSError:
                    pass

    return problems


def cmd_doctor(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    paths = default_paths(home)

    # Lightweight mode (no --profile): check CC Switch settings, DB meta, Codex TOML & DNS
    if not args.profile:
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

    profile = load_profile(expand_under_home(str(args.profile), home))
    isolated_dir = expand_under_home(
        args.isolated_claude_dir or str(profile.get("isolatedClaudeDir") or DEFAULT_ISOLATED_DIR),
        home,
    )
    assert_isolated_claude_dir(isolated_dir, home)

    checks: List[Dict[str, Any]] = []
    failed = False

    def record(name: str, ok: bool, detail: str) -> None:
        nonlocal failed
        if not ok:
            failed = True
        checks.append({"check": name, "ok": ok, "detail": detail})

    # 1. Official ~/.claude untouched
    expected_anth = normalize_anthropic_base(profile["anthropicBaseUrl"])
    official_settings = home / ".claude" / "settings.json"
    if official_settings.exists():
        try:
            off_env = load_jsonc(official_settings).get("env", {})
            off_url = str(off_env.get("ANTHROPIC_BASE_URL", "")).strip()
            record(
                "official_claude_untouched",
                off_url != expected_anth,
                "~/.claude/settings.json is separate from gateway" if off_url != expected_anth else "~/.claude points to gateway!",
            )
        except Exception as exc:
            record("official_claude_untouched", True, f"~/.claude/settings.json unread ({exc})")
    else:
        record("official_claude_untouched", True, "~/.claude/settings.json not present")

    # 2. Isolated dir check
    iso_settings = isolated_dir / "settings.json"
    iso_onboarding = isolated_dir / ".claude.json"
    if iso_settings.exists():
        env = load_jsonc(iso_settings).get("env", {})
        actual_url = str(env.get("ANTHROPIC_BASE_URL", ""))
        url_ok = actual_url == expected_anth and not actual_url.endswith("/v1")
        record("isolated_claude_settings", url_ok, f"base_url={actual_url}, model={env.get('ANTHROPIC_MODEL')}")
    else:
        record("isolated_claude_settings", False, f"Missing {iso_settings}")

    onboard_ok = iso_onboarding.exists() and bool(load_jsonc(iso_onboarding).get("hasCompletedOnboarding"))
    record("isolated_onboarding_bypass", onboard_ok, f"{iso_onboarding} hasCompletedOnboarding={onboard_ok}")

    # 3. CC Switch settings + DB meta check
    cc_settings_path = args.settings or paths["settings"]
    if cc_settings_path.exists():
        ccs = load_jsonc(cc_settings_path)
        cc_ok = (
            Path(str(ccs.get("claudeConfigDir", ""))).expanduser().resolve() == isolated_dir
            and bool(ccs.get("enableClaudePluginIntegration"))
        )
        record(
            "ccswitch_isolation",
            cc_ok,
            f"claudeConfigDir={ccs.get('claudeConfigDir')}, enableClaudePluginIntegration={ccs.get('enableClaudePluginIntegration')}",
        )
    else:
        record("ccswitch_isolation", True, "~/.cc-switch/settings.json not installed (skipped)")

    db_path = args.db or paths["db"]
    if db_path.exists():
        meta_issues: List[str] = []
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for pid, name, app_type, meta in conn.execute("SELECT id, name, app_type, meta FROM providers"):
                for issue in validate_provider_meta(meta or ""):
                    meta_issues.append(f"{app_type}/{name} ({pid}): {issue}")
        finally:
            conn.close()
        record("ccswitch_db_meta", not meta_issues, "clean" if not meta_issues else "; ".join(meta_issues))

    # 4. Codex TOML top-level token check
    codex_toml = args.codex_toml or paths["codex_toml"]
    if codex_toml.exists():
        top_part = re.split(r"^\[", codex_toml.read_text(encoding="utf-8"), maxsplit=1, flags=re.M)[0]
        bad_top = bool(re.search(r"^experimental_bearer_token\s*=", top_part, flags=re.M))
        record(
            "codex_toml_layout",
            not bad_top,
            "top-level experimental_bearer_token found (move inside [model_providers.<name>])" if bad_top else "clean",
        )

    # 5. VS Code check
    vsc_path = (
        expand_under_home(args.vscode_settings, home)
        if args.vscode_settings
        else default_vscode_settings_path(home)
    )
    if vsc_path.exists():
        vsc = load_jsonc(vsc_path)
        entries = vsc.get("claudeCode.environmentVariables", [])
        val = next((e.get("value") for e in entries if isinstance(e, dict) and e.get("name") == "CLAUDE_CONFIG_DIR"), None)
        vsc_ok = val is not None and Path(str(val)).expanduser().resolve() == isolated_dir
        record("vscode_claude_config_dir", vsc_ok, f"CLAUDE_CONFIG_DIR={val}")

        expected_wrapper = (isolated_dir / "bin" / "claude-gateway-wrapper.sh").resolve()
        actual_wrapper = vsc.get("claudeCode.claudeProcessWrapper")
        wrapper_ok = (
            actual_wrapper is not None
            and Path(str(actual_wrapper)).expanduser().resolve() == expected_wrapper
            and expected_wrapper.exists()
            and os.access(expected_wrapper, os.X_OK)
        )
        record(
            "vscode_l1_wrapper",
            wrapper_ok,
            f"claudeProcessWrapper={actual_wrapper}" + (" (executable OK)" if wrapper_ok else " (missing or not wired)"),
        )
    else:
        record("vscode_claude_config_dir", True, f"{vsc_path} not found (skipped)")

    # 6. Claude Shield version check (v5.1.18+ required)
    shield_candidates = [home / ".local" / "bin" / "claude-shield-core"]
    if args.home is None:
        which_shield = shutil.which("claude-shield-core")
        if which_shield:
            shield_candidates.append(Path(which_shield))
    shield_bin = next((c for c in shield_candidates if c.exists() and os.access(c, os.X_OK)), None)
    if shield_bin is not None:
        try:
            proc = subprocess.run(
                [str(shield_bin), "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            ver_out = (proc.stdout or proc.stderr).strip()
            ver = parse_semver(ver_out)
            if ver is None:
                record("claude_shield_version", True, f"Unrecognized version string: {ver_out}")
            elif ver >= MIN_CLAUDE_SHIELD_VERSION:
                record("claude_shield_version", True, f"claude-shield-core {ver[0]}.{ver[1]}.{ver[2]} (>= 5.1.18 OK)")
            else:
                record(
                    "claude_shield_version",
                    False,
                    f"claude-shield-core {ver[0]}.{ver[1]}.{ver[2]} < 5.1.18 will SIGKILL isolated VS Code Claude processes; upgrade Claude Shield to v5.1.18+",
                )
        except OSError as exc:
            record("claude_shield_version", True, f"Skipped Claude Shield check ({exc})")

    # 7. DNS / Fake-IP & Live /v1/models check
    if not args.offline:
        host = urllib.parse.urlparse(profile["openaiBaseUrl"]).hostname or ""
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            ips = sorted({info[4][0] for info in infos})
            hijacked = [ip for ip in ips if is_fake_ip(ip)]
            record(
                "dns_fake_ip_check",
                not hijacked,
                f"{host} -> {', '.join(ips)}" + (" (FAKE-IP 198.18.0.0/15 detected!)" if hijacked else " (clean)"),
            )
        except OSError as exc:
            record("dns_fake_ip_check", False, f"DNS resolution failed for {host}: {exc}")

        api_key = resolve_api_key(
            profile,
            home=home,
            isolated_dir=isolated_dir,
            api_key_env=args.api_key_env,
            reuse_existing=True,
            allow_missing=True,
        )
        if api_key:
            models_url = f"{normalize_openai_v1_base(profile['openaiBaseUrl'])}/models"
            req = urllib.request.Request(models_url, headers={"Authorization": f"Bearer {api_key}"})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    available = {m.get("id") for m in payload.get("data", []) if isinstance(m, dict)}
                    prefix = str(profile.get("discountPrefix") or "")
                    wanted = [
                        format_model_id(profile["models"]["sonnet"], prefix, "discount", ""),
                        format_model_id(profile["models"]["opus"], prefix, "discount", ""),
                        format_model_id(profile["models"]["sonnet"], prefix, "upstream", ""),
                    ]
                    missing = [m for m in dict.fromkeys(wanted) if m not in available]
                    record(
                        "gateway_models_live",
                        resp.status == 200 and not missing,
                        f"HTTP {resp.status}, total={len(available)}, missing={missing}",
                    )
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                record("gateway_models_live", False, f"Request failed: {exc}")
        else:
            record("gateway_models_live", False, "No API key available to query /v1/models")

    print(json.dumps({"ok": not failed, "checks": checks}, indent=2, ensure_ascii=False))
    return 0 if not failed else 1


# ---------------------------------------------------------------------------
# Commands: init, sidebar, apply, codex, switch
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    out_path = expand_under_home(args.output, home)
    interactive = sys.stdin.isatty() and not args.non_interactive

    def ask(label: str, default: str, override: Optional[str]) -> str:
        if override is not None:
            return override.strip()
        if not interactive:
            return default
        val = input(f"{label} [{default}]: ").strip()
        return val or default

    provider_name = ask("Provider display name", "Company", args.provider_name)
    provider_id = ask("Provider ID (lowercase)", re.sub(r"[^a-z0-9_-]", "-", provider_name.lower()), args.provider_id)
    anthropic_url = normalize_anthropic_base(
        ask("Anthropic base URL (no /v1)", "https://gateway.example.com/anthropic", args.anthropic_url)
    )
    openai_url = normalize_openai_v1_base(
        ask("OpenAI base URL (with /v1)", "https://gateway.example.com/openai/v1", args.openai_url)
    )
    discount_prefix = ask("Discount pool model prefix (blank if none)", "pool-", args.discount_prefix)
    sonnet = ask("Primary Sonnet model ID (without prefix)", "claude-sonnet-5-5", args.sonnet)
    opus = ask("Flagship Opus model ID (without prefix)", "claude-opus-5-5", args.opus)
    fable = ask("Fable / secondary flagship model ID", "gemini-4-neon", args.fable)
    haiku = ask("Haiku / subagent / default fallback model ID", "gemini-4-hydrogen", args.haiku)
    isolated_dir = ask("Isolated Claude config dir (NEVER ~/.claude)", DEFAULT_ISOLATED_DIR, args.isolated_claude_dir)
    assert_isolated_claude_dir(expand_under_home(isolated_dir, home), home)

    parsed_host = urllib.parse.urlparse(anthropic_url).hostname or ""
    no_proxy = [parsed_host] if parsed_host else []
    parts = parsed_host.split(".")
    if len(parts) >= 2:
        no_proxy.append("." + ".".join(parts[-2:]))

    profile = {
        "providerName": provider_name,
        "providerId": provider_id,
        "anthropicBaseUrl": anthropic_url,
        "openaiBaseUrl": openai_url,
        "apiKeyEnv": args.api_key_env or DEFAULT_API_KEY_ENV,
        "discountPrefix": discount_prefix,
        "discountLabel": "Discount Pool",
        "upstreamLabel": "Upstream Fallback",
        "isolatedClaudeDir": isolated_dir,
        "noProxyDomains": no_proxy,
        "sidebar": {"keep_apps": list(DEFAULT_KEEP_APPS)},
        "models": {
            "sonnet": sonnet,
            "opus": opus,
            "fable": fable,
            "haiku": haiku,
            "subagent": haiku,
            "default": haiku,
            "fast": args.fast or "glm-5.4",
            "codex": args.codex_model or "gpt-6.3-astra",
        },
        "upstreamOverrides": {"fable": opus},
        "displayNames": {
            "sonnet": format_display_name(sonnet, discount_prefix),
            "opus": format_display_name(opus, discount_prefix),
            "fable": format_display_name(fable, discount_prefix),
            "haiku": format_display_name(haiku, discount_prefix),
        },
        "context1mRoles": list(DEFAULT_CONTEXT_1M_ROLES),
        "contextSuffix": args.context_suffix,
        "autoCompactWindow": 1000000,
        "disableTelemetry": True,
        "disableBalanceQuery": True,
    }
    atomic_write_json(out_path, profile)
    print(f"Created gateway profile: {out_path}")
    print(f"Next: export {profile['apiKeyEnv']}=<your-key> && python3 scripts/ccswitch_craft.py apply --profile {out_path}")
    return 0


def cmd_sidebar(args: argparse.Namespace) -> int:
    if args.home is None:
        ensure_not_running(args.force)
    paths = default_paths(resolve_home(args.home) if args.home else None)
    target = args.settings or paths["settings"]
    visible = prune_sidebar(target, args.keep)
    shown = sorted(k for k, v in visible.items() if v)
    print(f"OK: updated {target} -> visible apps: {', '.join(shown)}")
    return 0


def cmd_codex(args: argparse.Namespace) -> int:
    if args.home is None:
        ensure_not_running(args.force)
    home = resolve_home(args.home)
    paths = default_paths(home)
    profile = load_jsonc(expand_under_home(str(args.profile), home))
    api_key = resolve_api_key(profile, args.api_key, home=home, api_key_env=args.api_key_env)
    pid, count = apply_codex_profile(
        profile,
        api_key=api_key or "",
        db_path=paths["db"],
        settings_path=paths["settings"],
        codex_toml_path=paths["codex_toml"],
        standalone_catalog_path=args.standalone_catalog,
        models_cache_path=paths["codex_cache"],
        ts=int(time.time()),
    )
    print(f"OK: configured Codex direct provider ({pid or 'toml-only'}) with {count} catalog models.")
    print("Next: open CC Switch to verify, and restart Codex (Cmd+Q) to pick up model list.")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    profile = load_profile(expand_under_home(args.profile, home))
    isolated_dir = expand_under_home(
        args.isolated_claude_dir or str(profile.get("isolatedClaudeDir") or DEFAULT_ISOLATED_DIR),
        home,
    )
    assert_isolated_claude_dir(isolated_dir, home)

    targets = [t.strip().lower() for t in args.targets.split(",") if t.strip()]
    if "all" in targets:
        targets = ["ccswitch", "vscode", "opencode", "codex"]
    valid_targets = {"ccswitch", "vscode", "opencode", "codex"}
    unknown = [t for t in targets if t not in valid_targets]
    if unknown:
        raise ValueError(f"Unknown targets: {', '.join(unknown)}. Valid: {', '.join(sorted(valid_targets))}")

    if args.home is None and not args.dry_run and any(t in {"ccswitch", "codex"} for t in targets):
        ensure_not_running(args.force)

    needs_key = any(t in {"ccswitch", "opencode", "codex"} for t in targets)
    api_key = (
        resolve_api_key(
            profile,
            home=home,
            isolated_dir=isolated_dir,
            api_key_env=args.api_key_env,
            api_key_stdin=args.api_key_stdin,
            reuse_existing=args.reuse_existing_key,
            dry_run=args.dry_run,
        )
        if needs_key
        else ""
    )

    ts = int(time.time())
    results: List[Dict[str, Any]] = []
    if "ccswitch" in targets:
        results.append(apply_ccswitch(profile, api_key or "", args.tier, isolated_dir, home, ts, args.dry_run))
    if "vscode" in targets:
        ws = args.open_workspace or (str(profile.get("defaultWorkspace") or "").strip() or None)
        if args.home is not None and not args.open_workspace:
            ws = None
        results.append(
            apply_vscode(
                isolated_dir,
                home,
                args.vscode_settings,
                ts,
                args.dry_run,
                open_workspace=ws,
                sync_trust=args.sync_trust,
                seed_home_trust=args.seed_home_trust,
            )
        )
    if "opencode" in targets:
        results.append(apply_opencode(profile, api_key or "", args.tier, home, ts, args.dry_run))
    if "codex" in targets:
        results.append(apply_codex(profile, api_key or "", args.tier, home, ts, args.dry_run))

    summary = {
        "mode": "dry-run" if args.dry_run else "applied",
        "tier": args.tier,
        "officialClaudeDirUntouched": str(home / ".claude"),
        "results": results,
    }
    print(json.dumps(mask_secrets(summary), indent=2, ensure_ascii=False))
    return 0


def cmd_switch(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    profile = load_profile(expand_under_home(args.profile, home))
    isolated_dir = expand_under_home(
        args.isolated_claude_dir or str(profile.get("isolatedClaudeDir") or DEFAULT_ISOLATED_DIR),
        home,
    )
    assert_isolated_claude_dir(isolated_dir, home)

    if args.tier == "discount" and not str(profile.get("discountPrefix") or "").strip():
        raise ValueError("Profile has no discountPrefix configured; cannot switch to discount tier.")
    if args.home is None and not args.dry_run:
        ensure_not_running(args.force)

    api_key = resolve_api_key(
        profile,
        home=home,
        isolated_dir=isolated_dir,
        api_key_env=args.api_key_env,
        reuse_existing=True,
        dry_run=args.dry_run,
    )
    ts = int(time.time())
    results = [apply_ccswitch(profile, api_key or "", args.tier, isolated_dir, home, ts, args.dry_run)]
    if (home / ".config" / "opencode" / "opencode.json").exists():
        results.append(apply_opencode(profile, api_key or "", args.tier, home, ts, args.dry_run))

    print(
        json.dumps(
            mask_secrets({"mode": "dry-run" if args.dry_run else "switched", "tier": args.tier, "results": results}),
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


# ---------------------------------------------------------------------------
# CLI Parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ccswitch_craft",
        description="Universal CC Switch, Codex, VS Code & OpenCode custom gateway & isolation CLI.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Create a local gateway profile JSON (no plaintext API key stored)")
    p_init.add_argument("--output", default="~/.config/cc-switch-craft/profile.json")
    p_init.add_argument("--home", default=None, help="Override $HOME (mainly for testing)")
    p_init.add_argument("--non-interactive", action="store_true")
    p_init.add_argument("--provider-name", default=None)
    p_init.add_argument("--provider-id", default=None)
    p_init.add_argument("--anthropic-url", default=None)
    p_init.add_argument("--openai-url", default=None)
    p_init.add_argument("--discount-prefix", default=None)
    p_init.add_argument("--sonnet", default=None)
    p_init.add_argument("--opus", default=None)
    p_init.add_argument("--fable", default=None)
    p_init.add_argument("--haiku", default=None)
    p_init.add_argument("--fast", default=None)
    p_init.add_argument("--codex-model", default=None)
    p_init.add_argument("--context-suffix", default="[1m]")
    p_init.add_argument("--isolated-claude-dir", default=None)
    p_init.add_argument("--api-key-env", default=DEFAULT_API_KEY_ENV)
    p_init.set_defaults(func=cmd_init)

    p_side = sub.add_parser("sidebar", help="Prune CC Switch sidebar visibleApps")
    p_side.add_argument("--keep", nargs="+", default=DEFAULT_KEEP_APPS, help="App IDs to keep visible")
    p_side.add_argument("--settings", type=Path, help="Override settings.json path")
    p_side.add_argument("--home", default=None)
    p_side.add_argument("--force", action="store_true", help="Run even if CC Switch is running")
    p_side.set_defaults(func=cmd_sidebar)

    p_apply = sub.add_parser("apply", help="Apply gateway profile to selected local tools")
    p_apply.add_argument("--profile", required=True, help="Path to gateway profile JSON")
    p_apply.add_argument("--targets", default="ccswitch,vscode,opencode", help="Comma list: ccswitch,vscode,opencode,codex,all")
    p_apply.add_argument("--tier", choices=["discount", "upstream"], default="discount")
    p_apply.add_argument("--isolated-claude-dir", default=None)
    p_apply.add_argument("--vscode-settings", default=None)
    p_apply.add_argument("--open-workspace", default=None, help="Open this non-$HOME workspace folder in VS Code after apply")
    p_apply.add_argument("--sync-trust", action="store_true", help="Sync trusted projects from ~/.claude.json into isolated .claude.json")
    p_apply.add_argument("--seed-home-trust", action="store_true", help="Also seed $HOME trust in isolated .claude.json (safe with L1 wrapper)")
    p_apply.add_argument("--api-key-env", default=None)
    p_apply.add_argument("--api-key-stdin", action="store_true", help="Read API key from stdin (shell-history safe)")
    p_apply.add_argument("--reuse-existing-key", action="store_true", help="Reuse key already present in isolated/opencode config")
    p_apply.add_argument("--dry-run", action="store_true", help="Preview changes with zero file writes")
    p_apply.add_argument("--force", action="store_true", help="Run even if CC Switch is running")
    p_apply.add_argument("--home", default=None, help="Override $HOME (mainly for testing)")
    p_apply.set_defaults(func=cmd_apply)

    p_codex = sub.add_parser("codex", help="Apply Codex custom direct gateway + native modelCatalog")
    p_codex.add_argument("--profile", type=Path, required=True, help="Path to local profile.json")
    p_codex.add_argument("--api-key", help="API key (prefer setting env var named in profile)")
    p_codex.add_argument("--api-key-env", default=None)
    p_codex.add_argument("--standalone-catalog", type=Path, help="Optional standalone model_catalog_json path")
    p_codex.add_argument("--home", default=None)
    p_codex.add_argument("--force", action="store_true", help="Run even if CC Switch is running")
    p_codex.set_defaults(func=cmd_codex)

    p_sw = sub.add_parser("switch", help="Switch active tier (discount <-> upstream) in one command")
    p_sw.add_argument("--profile", required=True)
    p_sw.add_argument("--tier", choices=["discount", "upstream"], required=True)
    p_sw.add_argument("--isolated-claude-dir", default=None)
    p_sw.add_argument("--api-key-env", default=None)
    p_sw.add_argument("--dry-run", action="store_true")
    p_sw.add_argument("--force", action="store_true", help="Run even if CC Switch is running")
    p_sw.add_argument("--home", default=None)
    p_sw.set_defaults(func=cmd_switch)

    p_doc = sub.add_parser("doctor", help="Audit isolation, CC Switch DB meta, Codex TOML, Claude Shield & DNS")
    p_doc.add_argument("--profile", default=None, help="Optional gateway profile JSON for full multi-tool audit")
    p_doc.add_argument("--isolated-claude-dir", default=None)
    p_doc.add_argument("--vscode-settings", default=None)
    p_doc.add_argument("--settings", type=Path, default=None)
    p_doc.add_argument("--db", type=Path, default=None)
    p_doc.add_argument("--codex-toml", type=Path, default=None)
    p_doc.add_argument("--api-key-env", default=None)
    p_doc.add_argument("--offline", action="store_true", help="Skip DNS and live /v1/models network checks")
    p_doc.add_argument("--home", default=None)
    p_doc.set_defaults(func=cmd_doctor)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
