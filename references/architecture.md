# Gateway, Isolation & CC Switch Architecture

## 1. Physical Directory Isolation (Zero Subscription Collision)

```text
Personal Subscription Track (UNTOUCHED)
  Claude Desktop / Claude Shield / default `claude` CLI
       │
       └── reads ~/.claude/ (settings.json, personal auth, subscription proxy)

Gateway / Team Quota Track (ISOLATED)
  CC Switch (claudeConfigDir = ~/.claude-ccswitch, enableClaudePluginIntegration = true)
       │  writes settings.json + .claude.json (hasCompletedOnboarding = true)
       ▼
  ~/.claude-ccswitch/
       ▲
       ├── VS Code Claude Code extension (claudeCode.environmentVariables + L1 wrapper)
       └── Terminal runs (`CLAUDE_CONFIG_DIR=~/.claude-ccswitch claude`)
```

### Why Physical Isolation Beats Toggling `~/.claude`
- **Parallel execution**: Official Claude Desktop and VS Code gateway sessions run simultaneously on completely separate networks and credentials.
- **Zero re-login churn**: Switching gateway tiers in CC Switch never overwrites personal OAuth/session files in `~/.claude/`.
- **Subscription guard compatibility (e.g. Claude Shield v5.1.18+)**: Process auditors that exempt non-Anthropic custom `ANTHROPIC_BASE_URL` + API token processes will never kill isolated VS Code gateway sessions, while keeping strict protection on `api.anthropic.com`.
- **Hard L1 boundary**: `scripts/ccswitch_craft.py` explicitly rejects `--isolated-claude-dir` if it resolves to `~/.claude`.

### L1 Process Wrapper (`claudeCode.claudeProcessWrapper`)
Relying solely on users "never opening `$HOME`" is fragile. `ccswitch_craft.py apply --targets vscode` installs a minimal POSIX wrapper at `<isolated_dir>/bin/claude-gateway-wrapper.sh` and wires it to VS Code's official `claudeCode.claudeProcessWrapper` setting:
1. Unconditionally exports `CLAUDE_CONFIG_DIR=<isolated_dir>` and unsets any leaked personal proxy env vars (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, lowercase variants).
2. When `pwd == $HOME`, rewrites `--setting-sources=user,project,local` → `--setting-sources=user` so `$HOME/.claude/settings.json` can **never** load as a project config—even if `$HOME` is opened and trusted by mistake. Inside real project subfolders, `user,project,local` passes through untouched.
3. Calls `exec "$BIN" "$@"` in-place so PID and `CLAUDE_CONFIG_DIR` stay intact for subscription guards like Claude Shield v5.1.18+.

### VS Code Extension Host History Isolation (`VSCODE_RESOLVING_ENVIRONMENT=1`)
- `claudeCode.environmentVariables` only applies to the spawned `claude` CLI child process, while VS Code's Extension Host (`Code Helper (Plugin)`) reads `process.env.CLAUDE_CONFIG_DIR || ~/.claude` to populate the sidebar *Recent sessions* list.
- **Never create duplicate wrapper `.app` bundles** (e.g. `~/Applications/VS Code (Gateway).app`).
- On macOS/Linux, native VS Code invokes the user's login shell with `VSCODE_RESOLVING_ENVIRONMENT=1` on startup. Placing `if [ "${VSCODE_RESOLVING_ENVIRONMENT:-}" = "1" ]; then export CLAUDE_CONFIG_DIR='<isolated_dir>'; fi` in `~/.zshrc`/`~/.bashrc` isolates *Recent sessions* inside the single native VS Code app while keeping normal Terminal, Claude Desktop, and Claude Shield 100% untouched. (Quit VS Code with `Cmd+Q` and reopen once.)

### VS Code + Isolated `CLAUDE_CONFIG_DIR`: Repeated Trust-Prompt Loop Fix
When VS Code runs `anthropic.claude-code` (`2.1.346+`) with an isolated `CLAUDE_CONFIG_DIR`:
1. **Empty windows default `cwd` to `$HOME`**: Claude Code marks `$HOME` trust writes as `session_only` from the UI (`workspaceTrust recorded nothing (session_only)`), so clicking **Trust folder** never persists.
2. **Split trust state**: Existing project trust lives in `~/.claude.json`, whereas isolated VS Code reads `<isolated_dir>/.claude.json`.
3. **Permanent fix**:
   - `apply --targets vscode` sets `"window.restoreWindows": "folders"` so blank `$HOME` windows are not restored on launch.
   - Pass `--sync-trust` to copy `projects[<path>].hasTrustDialogAccepted = true` entries from `~/.claude.json` into `<isolated_dir>/.claude.json` (preserving `0600` permissions), and optionally `--seed-home-trust` to seed `$HOME` on read (safe because the L1 wrapper enforces `--setting-sources=user` in `$HOME`).
   - Keep VS Code's native `security.workspace.trust.enabled` on; folder trust only governs repo-local `.claude/` / `.mcp.json` loading and has zero impact on OS/network egress guards.

---

## 2. Protocol & Endpoint Alignment Matrix

| Tool / Client | Config File | Protocol | Base URL Format | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Claude Code / CC Switch** | `~/.claude-ccswitch/settings.json` | Anthropic Messages | `https://<host>/anthropic` (no `/v1`) | `ANTHROPIC_MODEL` overrides `/model` & `model` |
| **OpenCode** | `~/.config/opencode/opencode.json` | `@ai-sdk/anthropic` | `https://<host>/anthropic/v1` (with `/v1`) | Register both `<prefix><model>` and `<model>` |
| **Codex** | `~/.codex/config.toml` + CC Switch DB | OpenAI Responses | `https://<host>/openai/v1` (with `/v1`) | `wire_api = "responses"`, `experimental_bearer_token` inside `[model_providers.<key>]`, native `modelCatalog` |
| **OpenAI-compatible CLIs** | Tool-specific | OpenAI Chat / Models | `https://<host>/openai/v1` (with `/v1`) | `/models` check is free on most gateways |

### Native CC Switch `modelCatalog` Schema (`app_type = 'codex'`)

Inside `~/.cc-switch/cc-switch.db` (`providers.settings_config`):
```json
{
  "auth": {},
  "config": "model_provider = \"custom\"\nmodel = \"<prefix>gpt-6.3-astra\"\n...",
  "modelCatalog": {
    "<prefix>gpt-6.3-astra": {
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
Keeping `providers.meta` at `{"commonConfigEnabled": true}` (omitting incomplete `usage_script`) avoids Rust serde parse errors in CC Switch 4.0.x.

### Telemetry & Proxy Hygiene
For isolated Claude gateway cards, always include:
```json
{
  "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
  "DISABLE_TELEMETRY": "1",
  "DISABLE_ERROR_REPORTING": "1",
  "DISABLE_GROWTHBOOK": "1",
  "DISABLE_AUTOUPDATER": "1",
  "NO_PROXY": "localhost,127.0.0.1,::1,<gateway-host>,.<gateway-domain>"
}
```

### TUN / Fake-IP Proxy Pitfall
If your workstation uses Clash / Mihomo / Sing-Box / Clearpath in TUN Fake-IP mode, internal or custom gateways may resolve to `198.18.0.x` and time out or fail TLS:
- Add direct routing rule: `DOMAIN-SUFFIX,<gateway-domain>,DIRECT`
- Add Fake-IP exclusion: `fake-ip-filter: '+.<gateway-domain>'`
- Run `python3 scripts/ccswitch_craft.py doctor --profile <profile>` to detect `198.18.0.0/15` resolution automatically.
