---
name: cc-switch-craft
description: >-
  Universal playbook and zero-dep CLI for configuring CC Switch 4.0.x alongside Claude Code,
  VS Code Claude Code, Codex, and OpenCode with custom/discounted AI gateways.
  Covers physical ~/.claude-ccswitch isolation (zero collision with Claude Desktop / personal
  subscriptions), two-tier (discount pool vs. upstream fallback) routing, sidebar slimming
  (visibleApps), safe CC Switch DB provider meta handling, native Codex modelCatalog unification,
  clean official display names, eliminating the Codex "Custom / Default" picker quirk, L1 VS Code
  process wrapper + VSCODE_RESOLVING_ENVIRONMENT=1 history isolation + repeated trust-prompt fix,
  Fake-IP DNS diagnostics, and headless OpenCode wingman workflows. Zero secrets hardcoded.
  中英通用：CC Switch、VS Code Claude Code、Codex 与 OpenCode 自定义/折扣网关一站式配置精华
  （物理分目录隔离不伤个人订阅、折扣/上游双档路由、侧栏精简、直连优先、原生模型目录统一管理、
  官方标准命名、解决 Codex “自定义 高”与额度横幅、解决 VS Code 隔离下反复信任弹窗与历史串号、
  OpenCode 无头编码副手全流程与避坑诊断）。
license: MIT
compatibility: Zero-dep Python 3.8+ (stdlib only) + POSIX shell. Works on macOS & Linux across Antigravity, Claude Code, Codex, Cursor, and OpenCode.
metadata:
  author: luvio-arlan
  version: "2.0.0"
---

# cc-switch-craft

> **Clean sidebar. Physical isolation. Direct gateway. Official display names. Unified switching.**

One portable Agent Skill and zero-dependency Python CLI (`scripts/ccswitch_craft.py`) for wiring **CC Switch (4.0.x) + VS Code Claude Code + Codex (CLI & Desktop) + OpenCode** to custom or discounted OpenAI/Anthropic-compatible gateways—keeping personal `~/.claude/` 100% untouched—plus a headless OpenCode wingman workflow.

> **Security Redline**: Never print, log, commit, or echo real API keys, internal gateway hostnames, or personal user paths. Represent keys as `xxx`, pass them via env vars (`$CUSTOM_GATEWAY_API_KEY`) or `--api-key-stdin`, and keep local `profile.json` gitignored.

---

## 1. Golden Rules (Gateway, Isolation & CC Switch Craft)

1. **Strict Protocol Alignment (Mismatch Always Fails)**

   | Client / SDK | Protocol | Required Base URL Shape |
   | :--- | :--- | :--- |
   | **Claude Code / CC Switch** | Anthropic Messages | `<gateway>/anthropic` (**no** trailing `/v1`) |
   | **OpenCode (`@ai-sdk/anthropic`)** | Anthropic Messages | `<gateway>/anthropic/v1` (**with** `/v1`) |
   | **Codex / OpenAI SDK / `/models`** | OpenAI Responses / Chat | `<gateway>/openai/v1` (**with** `/v1`) |

   - Mixing protocols produces cryptic `403 forbidden` or `{"detail":"Not Found"}`.
   - Under TUN proxies (Clash/Mihomo/Clearpath), add the gateway domain to `DIRECT` and `fake-ip-filter`. Any DNS result in `198.18.0.0/15` means Fake-IP is intercepting the gateway.

2. **Physical Directory Isolation (Zero Subscription Collision)**
   - **Never mutate `~/.claude/`**—reserve it exclusively for official Claude Desktop / personal subscription guards (e.g., Claude Shield `>= v5.1.18`, verified automatically by `doctor`).
   - Point **CC Switch** (`claudeConfigDir`) and **VS Code Claude Code** (`claudeCode.environmentVariables` → `CLAUDE_CONFIG_DIR`) to `~/.claude-ccswitch`, wire `claudeCode.claudeProcessWrapper` to `<isolated_dir>/bin/claude-gateway-wrapper.sh`, and set `"claudeCode.disableLoginPrompt": true`, `"claudeCode.hideOnboarding": true`, `"window.restoreWindows": "folders"`.
   - **Extension Host History Isolation Without Duplicate Icons (`VSCODE_RESOLVING_ENVIRONMENT=1`)**: Never create duplicate wrapper `.app` bundles. `apply --targets vscode` installs a scoped `if [ "${VSCODE_RESOLVING_ENVIRONMENT:-}" = "1" ]; then export CLAUDE_CONFIG_DIR=...; fi` block in `~/.zshrc` (and `~/.bashrc`), isolating VS Code *Recent sessions* while leaving Terminal, Claude Desktop, and Claude Shield untouched.
   - **L1 `$HOME` Protection & Trust-Prompt Loop Fix**: `claude-gateway-wrapper.sh` pins `CLAUDE_CONFIG_DIR`, unsets leaked personal proxy vars, and narrows `--setting-sources` to `user` when `cwd == $HOME`. Setting `"window.restoreWindows": "folders"` + `--sync-trust` (optionally `--seed-home-trust`) eliminates repeated *"Trust this folder in Claude Code?"* modals on launch.
   - Enable `enableClaudePluginIntegration: true` in CC Switch and write `{"hasCompletedOnboarding": true}` in `<isolated_dir>/.claude.json`.
   - For isolated terminal runs, prefix with `CLAUDE_CONFIG_DIR=~/.claude-ccswitch claude`.

3. **CC Switch Cleanliness & Safety Invariants**
   - **Always quit CC Switch completely (`Cmd + Q`)** before editing `settings.json` or `cc-switch.db` (enforced automatically unless `--force`).
   - **Slim Sidebar (`visibleApps`)**: Keep only the apps you use (default: `claude`, `claude-desktop`, `codex`, `opencode`).
   - **Direct Mode (`直连`)** over local proxy routing unless multi-provider failover is required.
   - **Clean Official Display Names**: Strip channel prefixes/parenthetical tags (e.g., `Claude Sonnet 5.5`, `Claude Opus 5.5`, `GPT-6.3 Astra`, `Gemini 4 Neon`, `Gemini 4 Hydrogen`).
   - **Safe `providers.meta` Schema**: Omit incomplete `usage_script` objects (or set `enabled: false` only when `enabled`, `language`, and `code` are all present) to prevent CC Switch Rust serde `missing field 'language'` red cards and `HTTP 403` balance badges.

4. **Two-Tier Routing & 6-Role Claude Mapping**
   - Discount pool (`<discountPrefix><model>`) for everyday coding; instant failover to upstream (`switch --tier upstream`) on `503 No available accounts` using the exact same URL and API key.
   - Default 6-role mapping (`[1m]` enabled on all except `haiku`):
     - `sonnet` → `Claude Sonnet 5.5` (`<prefix>claude-sonnet-5-5[1m]`)
     - `opus` → `Claude Opus 5.5` (`<prefix>claude-opus-5-5[1m]`)
     - `fable` → `Gemini 4 Neon` (`<prefix>gemini-4-neon[1m]`; upstream override → `Claude Opus 5.5`)
     - `haiku` → `Gemini 4 Hydrogen` (`<prefix>gemini-4-hydrogen`, no `[1m]`)
     - `subagent` & `default` (`ANTHROPIC_MODEL`) → `<prefix>gemini-4-hydrogen[1m]`

5. **Codex Custom Gateway Anatomy & Five Solved Traps**
   - `experimental_bearer_token` **must** live inside `[model_providers.<name>]` (top-level is silently ignored; `~/.codex/auth.json` stays untouched).
   - Populate CC Switch's native `settings_config.modelCatalog` so Codex Desktop shows custom/prefixed flagships and switching back to Official OpenAI stays seamless.
   - **"Custom High" (`自定义 高`) fix**: Click the model picker once and explicitly pick your flagship model (NOT `Default`) so `.codex-global-state.sqlite` flips `composer-model-picker-selection-mode-v1` to `"model"`.
   - **`requires_openai_auth` trade-off**: Default `false` prevents 0% personal ChatGPT quota from hard-locking the Send button (`↑`). Flip to `true` only when personal quota > 0% if you want built-in Voice Input (`🎤`).

---

## 2. One-Command CLI (`scripts/ccswitch_craft.py`)

First **quit CC Switch (`Cmd + Q`)**, create a gitignored local profile from [profile.example.json](./profile.example.json) (or via `init`), export your key (`export CUSTOM_GATEWAY_API_KEY=...`), then run:

```sh
# 0. Generate a local profile (no plaintext key stored)
python3 "<skill-dir>/scripts/ccswitch_craft.py" init \
  --output ~/.config/cc-switch-craft/profile.json

# 1. Slim CC Switch sidebar to your 4 active apps
python3 "<skill-dir>/scripts/ccswitch_craft.py" sidebar \
  --keep claude claude-desktop codex opencode

# 2. Dry-run preview (zero writes, secrets masked)
python3 "<skill-dir>/scripts/ccswitch_craft.py" apply \
  --profile ~/.config/cc-switch-craft/profile.json --targets all --dry-run

# 3. Apply across CC Switch + isolated ~/.claude-ccswitch + VS Code + OpenCode + Codex
python3 "<skill-dir>/scripts/ccswitch_craft.py" apply \
  --profile ~/.config/cc-switch-craft/profile.json \
  --targets all --sync-trust --open-workspace ~/workspace

# 4. Or apply Codex direct provider + native modelCatalog standalone
python3 "<skill-dir>/scripts/ccswitch_craft.py" codex --profile profile.json

# 5. Instant tier switch (discount <-> upstream)
python3 "<skill-dir>/scripts/ccswitch_craft.py" switch \
  --profile ~/.config/cc-switch-craft/profile.json --tier upstream

# 6. Full health audit (isolation, DB meta, Codex TOML, Claude Shield, Fake-IP, /v1/models)
python3 "<skill-dir>/scripts/ccswitch_craft.py" doctor \
  --profile ~/.config/cc-switch-craft/profile.json
```

---

## 3. Headless OpenCode Wingman Closed Loop

When delegating implementation or refactoring to headless OpenCode (`opencode` or `/Applications/OpenCode.app/Contents/Resources/opencode-cli`):

1. **Discover models first**: Run `opencode models` (never print `apiKey`). Always pass `--model` explicitly.
2. **Route by task complexity**:
   - Hard architecture / deep refactor / high-bar UI → `<provider>/<prefix><opus>`
   - Daily feature work / tests / routine fixes → `<provider>/<prefix><sonnet>`
   - Large repo / 1M-context ingestion → `<provider>/<prefix><longContext>` (fallback to Sonnet on `503`)
   - High-volume batch / quick scripts → `<provider>/<prefix><fast>`
3. **Dispatch cleanly**:
   ```sh
   cd "<project_dir>" && opencode run \
     --model "<provider>/<model>" --auto \
     "<clear objective, constraints, and acceptance criteria>"
   ```
   Use `--worktree` for high-risk refactors, `--archived` for one-off checks, `--session <id>` / `--continue` to resume.
4. **Controller Verification (Mandatory)**: Inspect `git status` & `git diff`, run lint/build/test commands directly, and report model chosen, files changed, and verification evidence.

---

## 4. Progressive Disclosure References

Load under `<skill-dir>/references/` strictly on demand:
- Isolation architecture, L1 wrapper, VS Code trust-prompt fix, protocol matrix, Claude Shield & Fake-IP bypass → [references/architecture.md](./references/architecture.md)
- Headless OpenCode wingman routing, parallel worktrees, dual-model review → [references/wingman-playbook.md](./references/wingman-playbook.md)
- Error-code & symptom troubleshooting matrix (`401`, `403`, `404`, `503`, Fake-IP, Codex picker/voice, VS Code trust/history, `meta` parse error) → [references/troubleshooting.md](./references/troubleshooting.md)
