<h1 align="center">cc-switch-craft</h1>

<p align="center">
  <strong>Clean sidebar · Physical isolation · Direct gateway · Official display names · Unified switching</strong><br/>
  <sub>Universal Agent Skill &amp; zero-dep Python CLI for configuring CC Switch 4.0.x, VS Code Claude Code, Codex, and OpenCode with custom/discounted AI gateways—keeping personal <code>~/.claude/</code> 100% untouched.</sub>
</p>

<p align="center">
  <strong>English</strong> ·
  <a href="./README.zh-CN.md">简体中文</a> ·
  <a href="./SKILL.md">SKILL.md</a> ·
  <a href="https://github.com/luvio-arlan/cc-switch-craft/actions/workflows/ci.yml"><img src="https://github.com/luvio-arlan/cc-switch-craft/actions/workflows/ci.yml/badge.svg" alt="CI" valign="middle" /></a> ·
  <code>Zero-Dep Python 3.8+</code> · <code>MIT</code>
</p>

---

## Why This Exists

Wiring **CC Switch (4.0.x)**, **VS Code Claude Code**, **Codex (CLI + Desktop)**, and **OpenCode** to a custom or discounted AI gateway repeatedly trips over subtle, undocumented traps:

1. **Subscription collision & history leakage**: Writing gateway tokens into `~/.claude/` breaks Claude Desktop / personal subscriptions, while VS Code's Extension Host still reads `~/.claude/projects/` unless isolated via `VSCODE_RESOLVING_ENVIRONMENT=1` (with zero duplicate `.app` icons).
2. **VS Code + isolated `CLAUDE_CONFIG_DIR` infinite trust-prompt loop**: Blank VS Code windows default `cwd` to `$HOME`, which Claude Code refuses to persist (`session_only`), while isolated `~/.claude-ccswitch/.claude.json` lacks trust records from `~/.claude.json`. Solved with `"window.restoreWindows": "folders"`, an L1 `claudeProcessWrapper` (`--setting-sources=user` in `$HOME`), and `--sync-trust`.
3. **Sidebar clutter & silent overwrites**: Editing `~/.cc-switch/settings.json` or `cc-switch.db` while CC Switch is running gets reverted on quit; `ccswitch_craft.py` blocks live writes unless `--force`.
4. **Broken `providers.meta` cards & balance `403`s**: Incomplete `usage_script` entries trigger Rust serde `missing field 'language'` red banners, and unsupported `/user/balance` probes show false `403` badges.
5. **Codex custom provider traps**: Missing newer models / clicking "Default" reverts `config.toml`; `"Custom High"` (`自定义 高`) picker stickiness; top-level `experimental_bearer_token` silently ignored; and `requires_openai_auth` locking the Send button (`↑`) when personal quota is 0%.
6. **Protocol mismatches & TUN Fake-IP hijacking**: Mixing `/anthropic`, `/anthropic/v1`, and `/openai/v1`, or resolving internal gateways to `198.18.0.0/15` Fake-IPs.

`cc-switch-craft` unifies all of these fixes (including the former `agent-gateway-kit` multi-tool isolation & OpenCode wingman playbook) into **one portable Agent Skill (`SKILL.md` + `references/`)** and **one zero-dependency Python CLI (`scripts/ccswitch_craft.py`)**.

---

## Quick Start

### 1. One-Click Install as an Agent Skill

```sh
curl -fsSL https://raw.githubusercontent.com/luvio-arlan/cc-switch-craft/main/install.sh | sh
# Or from a local checkout (supports --agent, --all, --project, --link, --uninstall, --dry-run):
./install.sh --all
```

### 2. Configure Locally with the Zero-Dep CLI

First, **completely quit CC Switch (`Cmd + Q`)**.

```sh
# 1. Generate a gitignored local profile (no plaintext API key stored)
python3 scripts/ccswitch_craft.py init --output ~/.config/cc-switch-craft/profile.json

# 2. Slim CC Switch sidebar to only the apps you use
python3 scripts/ccswitch_craft.py sidebar --keep claude claude-desktop codex opencode

# 3. Export your API key (never committed or printed) & preview with --dry-run
export CUSTOM_GATEWAY_API_KEY="YOUR_API_KEY"
python3 scripts/ccswitch_craft.py apply --profile ~/.config/cc-switch-craft/profile.json --targets all --dry-run

# 4. Apply across CC Switch + isolated ~/.claude-ccswitch + VS Code + OpenCode + Codex
python3 scripts/ccswitch_craft.py apply \
  --profile ~/.config/cc-switch-craft/profile.json \
  --targets all --sync-trust --open-workspace ~/workspace

# 5. Instant failover between discount pool and upstream
python3 scripts/ccswitch_craft.py switch --profile ~/.config/cc-switch-craft/profile.json --tier upstream

# 6. Read-only health check (isolation, DB meta, Codex TOML, Claude Shield, Fake-IP, /v1/models)
python3 scripts/ccswitch_craft.py doctor --profile ~/.config/cc-switch-craft/profile.json
```

---

## What It Enforces

| Area | Built-In Standard |
| :--- | :--- |
| **Physical Isolation (L1)** | Hard-refuses to mutate `~/.claude/`; isolates CC Switch + VS Code to `~/.claude-ccswitch` with `0600` secret files & backups |
| **VS Code L1 Wrapper & History** | Installs `claude-gateway-wrapper.sh` (pins `CLAUDE_CONFIG_DIR`, strips proxies, guards `$HOME`), `VSCODE_RESOLVING_ENVIRONMENT=1` shell hook (zero duplicate `.app` icons), `"window.restoreWindows": "folders"`, and `--sync-trust` |
| **Two-Tier & 6-Role Routing** | Discount pool vs. upstream fallback (`switch --tier`), 6-role Claude mapping with selective `[1m]`, telemetry disabled, `NO_PROXY` hygiene |
| **Sidebar & DB Schema Safety** | Prunes `visibleApps` (default: `claude`, `claude-desktop`, `codex`, `opencode`), blocks writes while CC Switch is running, sanitizes `providers.meta` |
| **Codex Native Catalog** | Writes CC Switch `settings_config.modelCatalog` with clean official names, puts `experimental_bearer_token` inside `[model_providers.custom]` leaving `~/.codex/auth.json` untouched, defaults `requires_openai_auth = false` |
| **Diagnostics & Guardrails** | `doctor` checks isolation, DB meta, Codex TOML, `claude-shield-core >= 5.1.18`, DNS Fake-IP (`198.18.0.0/15`), and live `/v1/models` |
| **Headless OpenCode Wingman** | Progressive-disclosure playbook for controller + `opencode run --auto --worktree` multi-model workflows |

---

## Repository Structure

```text
cc-switch-craft/
├── SKILL.md                        # Portable Agent Skill (Antigravity / Claude Code / Codex / Cursor / OpenCode)
├── README.md                       # English guide
├── README.zh-CN.md                 # 简体中文指南
├── profile.example.json            # Unified configuration template (copy to gitignored profile.json)
├── install.sh                      # Universal POSIX one-click installer (--agent/--all/--project/--link/--uninstall)
├── references/
│   ├── architecture.md             # Isolation architecture, L1 wrapper, trust-prompt fix & protocol matrix
│   ├── troubleshooting.md          # Full HTTP, Fake-IP, Codex, VS Code & CC Switch troubleshooting matrix
│   └── wingman-playbook.md         # Headless OpenCode wingman routing & worktree playbook
├── scripts/
│   ├── ccswitch_craft.py           # Zero-dep Python 3.8+ CLI (init / sidebar / apply / codex / switch / doctor)
│   └── verify.sh                   # Blocking 4-step verification gate
├── tests/test_ccswitch_craft.py    # T0/T1/T2 unit, parity, security negative-control & leak-guard suite
└── .github/workflows/ci.yml        # Matrix CI (Ubuntu + macOS, Python 3.11 & 3.12)
```

---

## Verification

```sh
./scripts/verify.sh
```

## License

MIT
