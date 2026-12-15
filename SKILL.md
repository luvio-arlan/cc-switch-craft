---
name: cc-switch-craft
description: >-
  Universal playbook and zero-dep CLI for configuring CC Switch 4.0.x alongside Codex,
  Claude Code, Claude Desktop, and OpenCode with custom/discounted AI gateways.
  Covers sidebar slimming (visibleApps), direct mode vs local proxy, safe CC Switch DB
  provider meta handling, native Codex modelCatalog unification, clean official model
  display names, eliminating the Codex "Custom / Default" picker quirk, Fake-IP DNS
  diagnostics, and fixing repeated VS Code Claude Code folder-trust prompts under isolated
  CLAUDE_CONFIG_DIR setups. Zero company or secret info hardcoded.
  中英通用：CC Switch 与 Codex 自定义网关配置精华（侧栏精简、直连优先、原生模型目录统一管理、
  官方标准命名、剔除旧模型、解决 Codex 显示“自定义 高”与额度横幅、解决 VS Code 隔离
  CLAUDE_CONFIG_DIR 下 Claude Code 反复弹出信任窗口、避坑诊断）。
license: MIT
compatibility: Zero-dep Python 3.8+ CLI; works with Antigravity, Claude Code, Codex, and OpenCode.
---

# cc-switch-craft

> **Clean sidebar. Direct gateway. Official display names. Unified switching in CC Switch.**

This skill distills the practical setup rules, UX preferences, and non-obvious failure modes when wiring **CC Switch (4.0.x)** and **Codex (CLI + Desktop)** to a custom or discounted OpenAI/Anthropic-compatible AI gateway.

> **Security Rule**: Never print, log, or commit real API keys, internal gateway hostnames, or personal user paths. Always pass keys via environment variables (`$CUSTOM_GATEWAY_API_KEY`) and keep local `profile.json` gitignored.

---

## 1. Core Configuration Principles & User Preferences

1. **Slim the CC Switch Sidebar (`~/.cc-switch/settings.json` → `visibleApps`)**
   - Keep only the tools you actually use (commonly 4 apps: `claude`, `claude-desktop`, `codex`, `opencode`) set to `true`; hide all others (`false`).
   - **Critical Rule**: Always **quit CC Switch completely (`Cmd + Q`)** before editing `settings.json` or `cc-switch.db`. If CC Switch is running, it can flush its in-memory state on exit and overwrite your edits.
2. **Use Direct Mode (`直连`) for Custom Gateways**
   - Pick **Direct (`直连`)** rather than Local Proxy Routing/Aggregation (`路由` / `聚合`) unless you explicitly need multi-provider failover. Direct mode keeps latency minimal and avoids local proxy lifecycle issues.
3. **Single Focused Channel — No Redundant Fallback Clutter**
   - When using a discounted/prefixed gateway channel (e.g., `<prefix>-gpt-6.3-astra`), keep only the channel you actually intend to spend from. Do not clutter the switcher with full-price fallback cards unless explicitly requested.
4. **Clean Official Display Names & Pruned Shortlist**
   - Drop legacy/weaker models from the picker (e.g., remove older generation models you never want to select).
   - Use **exact official display names** without noisy parenthetical suffixes (e.g., `GPT-6.3 Astra`, `Gemini 4 Neon`, `Gemini 4 Hydrogen` — NOT `GPT-6.3 Astra (Discount)`).
   - Keep a tight 1–3 model shortlist: primary coding flagship + optional 1M-context partners.
5. **Unified Switching Inside CC Switch (`settings_config.modelCatalog`)**
   - Populate CC Switch's native `settings_config.modelCatalog` map inside `~/.cc-switch/cc-switch.db` rather than hardcoding a separate `model_catalog_json` inside the card's TOML.
   - That way, CC Switch shows the models inside its own **"Model List" (`模型列表`)** UI and manages `~/.codex/cc-switch-model-catalog.json` cleanly when you switch back and forth between your custom gateway and Official OpenAI.

---

## 2. Protocol & Endpoint Matching

| Protocol | Base URL Pattern | Typical Clients |
| :--- | :--- | :--- |
| **OpenAI Responses / Chat** | `https://api.example.com/openai/v1` | Codex (`wire_api = "responses"`), OpenAI-compatible CLIs (`/chat/completions`) |
| **Anthropic Messages** | `https://api.example.com/anthropic` | Claude Code (no `/v1`), OpenCode `@ai-sdk/anthropic` (append `/v1`) |

- Mixing protocols produces cryptic `403 forbidden` or `{"detail":"Not Found"}` errors.
- If using a local TUN proxy (Clash/Mihomo/Clearpath), add the gateway domain to `DIRECT` rules and `fake-ip-filter`. A DNS result in `198.18.0.0/15` means TUN Fake-IP is intercepting the gateway.

---

## 3. Codex Custom Gateway Anatomy (`~/.codex/config.toml`)

```toml
model_provider = "custom"
model = "<prefix>-gpt-6.3-astra"
model_reasoning_effort = "high"

[model_providers.custom]
name = "custom"
base_url = "https://api.example.com/openai/v1"
wire_api = "responses"
requires_openai_auth = false
experimental_bearer_token = "YOUR_API_KEY"
```

### Five High-Impact Gotchas (Solved)

1. **`experimental_bearer_token` MUST be inside `[model_providers.<name>]`**
   - Codex silently ignores a top-level `experimental_bearer_token`. Placing it inside `[model_providers.custom]` authenticates custom requests while leaving `~/.codex/auth.json` (your official account login) untouched.
2. **Missing newer models / clicking "Default" reverts `config.toml` to an older model**
   - On a `custom` provider, Codex Desktop does not fetch the online ChatGPT model list and falls back to a bundled static list (missing newer flagships and prefixed model IDs). Clicking "Default" in the dropdown can overwrite `config.toml` with an old bundled model.
   - **Fix**: Define models in CC Switch's native `settings_config.modelCatalog` (or via `model_catalog_json`), then restart Codex (`Cmd + Q`).
3. **Why new chats show "Custom High" (`自定义 高`) instead of the model name (`GPT-6.3 Astra 高`)**
   - Codex Desktop persists picker mode in `~/.codex/.codex-global-state.sqlite` under key `composer-model-picker-selection-mode-v1` (scoped per account).
   - If the value is `"default"`, the button displays `自定义` (Custom/Default) even when `config.toml` is already routing to your target model.
   - **Fix**: Click the picker button once and explicitly select your model (e.g., `GPT-6.3 Astra`, NOT `Default`). Codex flips the mode to `"model"` and shows the model name on every new chat thereafter. (Old threads resumed from a different uncataloged slug also display `自定义` until switched.)
4. **`requires_openai_auth` trade-off: Send-button lockout vs. Voice Input (`🎤`)**
   - **`false` (safe default — required whenever personal quota is 0%)**: Skips personal ChatGPT account checks so the Send button (`↑`) is **never locked** and no quota banner appears. Trade-off: `account/read` returns `account: null`, which hides Codex Desktop's built-in Voice Dictation button (`🎤`) — use OS dictation instead.
   - **`true` (only when personal quota > 0%)**: Keeps the ChatGPT session active so built-in Voice Input (`🎤`) works, while actual chat requests still route to `[model_providers.custom]` via `experimental_bearer_token` without burning personal quota. **Gotcha**: If your personal ChatGPT account is already at 0% quota, Codex Desktop UI **hard-disables the Send button (`↑`)** until your personal quota resets; keep `false` until reset, then switch back to `true` for both Voice Input and unlimited custom-gateway sending.
5. **CC Switch red error card: `meta 无法解析: missing field 'language'`**
   - CC Switch's Rust `ProviderMeta` parser requires every `usage_script` object to include `enabled`, `language`, and `code`.
   - For gateways that do not expose `/user/balance`, **omit `usage_script` entirely** and store `{"commonConfigEnabled": true}` in `providers.meta`.

---

## 4. Native CC Switch `modelCatalog` Schema

Inside `~/.cc-switch/cc-switch.db` (`providers.settings_config` for `app_type = 'codex'`):

```json
{
  "auth": {},
  "config": "model_provider = \"custom\"\nmodel = \"<prefix>-gpt-6.3-astra\"\n...",
  "modelCatalog": {
    "<prefix>-gpt-6.3-astra": {
      "displayName": "GPT-6.3 Astra",
      "contextWindow": 272000,
      "supportsParallelToolCalls": true,
      "inputModalities": ["text", "image"],
      "reasoningLevels": ["low", "medium", "high", "xhigh"],
      "defaultReasoningLevel": "high"
    }
  }
}
```

---

## 5. VS Code + Isolated `CLAUDE_CONFIG_DIR` (`~/.claude-ccswitch`): Repeated Trust Prompt Loop

When VS Code runs the Claude Code extension (`anthropic.claude-code` 2.1.346+) with an isolated `CLAUDE_CONFIG_DIR` (e.g. `~/.claude-ccswitch`) and a process wrapper, users can hit a recurring **`Trust this folder in Claude Code?`** modal on every VS Code launch even after clicking **Trust folder**.

### Root Cause (Two Stacking Factors)
1. **Empty VS Code windows default `cwd` to `$HOME`, and Claude Code refuses to persist `$HOME` trust from the UI**:
   - With `"window.restoreWindows": "all"` (or any new empty window) and the Claude Code sidebar open, the extension starts with `cwd = $HOME`.
   - Newer Claude Code checks `claude --setting-sources user workspace-trust --json` and explicitly marks `$HOME` as `session_only` on write (`workspaceTrust recorded nothing (session_only)` / `Claude Code did not record workspace trust for $HOME; the folder is asked about again in a new window`). Clicking **Trust folder** never writes `$HOME` into `.claude.json`, so the prompt loops on every new empty window.
2. **Split trust state across `CLAUDE_CONFIG_DIR`**:
   - Existing project trust records live in `~/.claude.json`, while the isolated VS Code instance reads `$CLAUDE_CONFIG_DIR/.claude.json` (e.g. `~/.claude-ccswitch/.claude.json`). Previously trusted projects prompt once again until recorded in the isolated `.claude.json`.

### Permanent Fix (Recommended: Steps 1 + 2)
1. **Stop VS Code from restoring empty windows**: Set `"window.restoreWindows": "folders"` in VS Code User `settings.json` (`~/Library/Application Support/Code/User/settings.json` on macOS).
2. **Sync project trust & optionally seed `$HOME` in `$CLAUDE_CONFIG_DIR/.claude.json`** (back up first, preserve `0600` mode):
   - Copy `projects[<path>].hasTrustDialogAccepted = true` entries from `~/.claude.json` into `$CLAUDE_CONFIG_DIR/.claude.json`.
   - Although the UI button refuses to *write* `$HOME`, `claude workspace-trust --json` *does* honor an explicit `"$HOME": {"hasTrustDialogAccepted": true}` entry on read. Seeding `$HOME` eliminates prompts on blank windows too (safe when your wrapper forces `--setting-sources=user` whenever `cwd == $HOME`).
3. **Verify & restart**: Run `CLAUDE_CONFIG_DIR="$HOME/.claude-ccswitch" <claude-bin> --setting-sources user workspace-trust --json` inside `$HOME` and your project folders to confirm `{"trusted": true}`, then fully quit and reopen VS Code (`Cmd + Q`).
4. **Security boundary note**:
   - Keep VS Code's native `security.workspace.trust.enabled` enabled unless you specifically want to turn off VS Code's untrusted-repo guard.
   - Folder trust only governs loading repo-local `.claude/settings.json` / `.mcp.json` / `.vscode` configs; it has **zero impact** on OS/network-layer egress isolation or anti-leak tools (e.g. local proxy gates / `pf` guards).

---

## 6. Automated CLI Usage (`scripts/ccswitch_craft.py`)

```bash
# 1. Quit CC Switch (Cmd+Q), then slim the sidebar to 4 apps
python3 scripts/ccswitch_craft.py sidebar --keep claude claude-desktop codex opencode

# 2. Copy profile.example.json -> profile.json (gitignored), export key, apply Codex setup
export CUSTOM_GATEWAY_API_KEY="YOUR_API_KEY"
python3 scripts/ccswitch_craft.py codex --profile profile.json

# 3. Verify CC Switch DB meta, Codex TOML layout, and Fake-IP DNS
python3 scripts/ccswitch_craft.py doctor
```

### Verification Checklist
1. `python3 scripts/ccswitch_craft.py doctor` exits `0`.
2. Reopen CC Switch → confirm zero red parse-error cards and your 4-app sidebar.
3. Quit and reopen Codex (`Cmd + Q`) → explicitly pick your flagship model once in the dropdown so `composer-model-picker-selection-mode-v1` switches to `"model"`.
4. Run a smoke test: `codex exec --skip-git-repo-check "reply ok"` and confirm `provider: custom` + target `model:` in the header.
