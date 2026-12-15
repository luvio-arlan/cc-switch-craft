<h1 align="center">cc-switch-craft</h1>

<p align="center">
  <strong>Clean sidebar. Direct gateway. Official display names. Unified switching.</strong><br/>
  <sub>Universal Agent Skill &amp; zero-dep Python CLI for tuning CC Switch 4.0.x + Codex custom gateways without hitting hidden UI, schema, or auth traps.</sub>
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

Wiring **CC Switch (4.0.x)** and **Codex (CLI + Desktop)** / **VS Code Claude Code** to a custom or discounted gateway repeatedly trips over seven subtle, undocumented traps:

1. **Sidebar clutter & silent overwrites**: Dozens of unused apps crowd CC Switch's sidebar, and editing `settings.json` while CC Switch is running gets silently reverted on quit.
2. **Broken `providers.meta` cards**: Writing an incomplete `usage_script` into `cc-switch.db` triggers `missing field 'language'` red error banners in CC Switch.
3. **Missing flagship models on custom providers**: Once Codex switches to `model_provider = "custom"`, it stops fetching the online ChatGPT model list and falls back to a stale bundled list—clicking "Default" can even overwrite `config.toml` with an older model.
4. **"Custom High" (`自定义 高`) instead of the model name**: Codex Desktop stores picker mode in `.codex-global-state.sqlite` (`composer-model-picker-selection-mode-v1`); when stuck on `"default"`, every new chat shows `Custom` instead of the actual model name.
5. **Noisy naming & unwanted fallback clutter**: Appending channel tags to model names breaks visual polish, and keeping full-price fallback cards risks accidental overspending.
6. **Top-level token & Fake-IP traps**: Codex ignores top-level `experimental_bearer_token`, and TUN Fake-IP (`198.18.0.0/15`) silently breaks direct gateway requests.
7. **VS Code + isolated `CLAUDE_CONFIG_DIR` infinite trust-prompt loop**: Newer Claude Code extensions check `workspace-trust` on launch; empty VS Code windows default `cwd` to `$HOME`, which Claude Code refuses to persist from the UI (`session_only`), while isolated `~/.claude-ccswitch/.claude.json` lacks trust records from `~/.claude.json`. Fix by setting `"window.restoreWindows": "folders"`, syncing trusted projects (and optionally `$HOME` when wrapped with `--setting-sources=user`) into `$CLAUDE_CONFIG_DIR/.claude.json`, and fully restarting VS Code (`Cmd + Q`)—with zero impact on network/egress isolation guards.

`cc-switch-craft` packages all of these fixes into **one portable Agent Skill (`SKILL.md`)** and **one zero-dependency Python CLI (`scripts/ccswitch_craft.py`)**.

---

## Quick Start

### 1. Install as an Agent Skill (Antigravity / Claude Code / Codex)

```bash
git clone https://github.com/luvio-arlan/cc-switch-craft.git
cd cc-switch-craft
./install.sh
```

Now any AI coding assistant on your machine can load `cc-switch-craft` and configure CC Switch + Codex according to your clean defaults.

### 2. Configure Locally with the Zero-Dep CLI

First, **completely quit CC Switch (`Cmd + Q`)**.

```bash
# Slim the CC Switch sidebar to only the apps you use
python3 scripts/ccswitch_craft.py sidebar --keep claude claude-desktop codex opencode

# Copy the generic template into a gitignored local profile
cp profile.example.json profile.json
# Edit profile.json with your gateway URL & preferred model IDs (keep clean official display_name)

# Export your API key (never stored in the repo or printed to stdout)
export CUSTOM_GATEWAY_API_KEY="YOUR_API_KEY"

# Write CC Switch native modelCatalog + direct Codex provider + ~/.codex/config.toml
python3 scripts/ccswitch_craft.py codex --profile profile.json

# Verify DB meta, Codex TOML layout, and DNS Fake-IP status
python3 scripts/ccswitch_craft.py doctor
```

Then reopen CC Switch and restart Codex (`Cmd + Q`). In Codex Desktop, click the model picker once and select your flagship model explicitly (not "Default") so every new chat displays its official name.

---

## What It Enforces

| Area | Built-In Standard |
| :--- | :--- |
| **Sidebar (`visibleApps`)** | Keeps only your specified apps (default: `claude`, `claude-desktop`, `codex`, `opencode`); refuses to write while CC Switch is running |
| **Connection Mode** | Direct (`直连`) custom provider—no local proxy overhead |
| **CC Switch Native Catalog** | Writes `settings_config.modelCatalog` directly so CC Switch manages `cc-switch-model-catalog.json` when switching between custom & official |
| **Model Naming** | Clean official names (`GPT-6.3 Astra`, `Gemini 4 Neon`, `Gemini 4 Hydrogen`) with zero parenthetical noise |
| **Auth & Voice Trade-Off** | Writes `experimental_bearer_token` inside `[model_providers.custom]` preserving `~/.codex/auth.json`; defaults `requires_openai_auth = false` so 0% personal quota never locks the Send button (flip to `true` once personal quota > 0% if you want built-in Voice Input `🎤`) |
| **DB Schema Safety** | Always writes `{"commonConfigEnabled": true}` (omits partial `usage_script`) |
| **Zero Secret Leaks** | API key comes from env var, never logged; CI enforces zero hardcoded secrets or personal paths |

---

## Repository Structure

```text
cc-switch-craft/
├── SKILL.md                    # Portable Agent Skill (Antigravity / Claude Code / Codex / OpenCode)
├── README.md                   # English guide
├── README.zh-CN.md             # 简体中文指南
├── profile.example.json        # Generic configuration template (copy to gitignored profile.json)
├── install.sh                  # Installs SKILL.md + CLI into standard agent skill directories
├── scripts/ccswitch_craft.py   # Zero-dep Python 3.8+ CLI (sidebar / codex / doctor)
├── tests/test_ccswitch_craft.py# Unit & negative-control test suite
└── .github/workflows/ci.yml    # Automated tests & leak guard
```

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT
