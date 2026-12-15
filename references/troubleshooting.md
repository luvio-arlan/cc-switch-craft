# Gateway, CC Switch & Codex Troubleshooting Matrix

Run the built-in read-only diagnostic first (never prints your API key):

```sh
python3 scripts/ccswitch_craft.py doctor --profile <profile.json>
# Or lightweight CC Switch + Codex check without a profile:
python3 scripts/ccswitch_craft.py doctor
```

| Symptom / Error | Root Cause | Fix |
| :--- | :--- | :--- |
| `401 Unauthorized: invalid api key` | Missing or wrong key in env/profile | Re-export `CUSTOM_GATEWAY_API_KEY` and re-run `apply` / `codex` |
| `403 forbidden: model not allowed` / `404 not authorized` | Model ID not permitted on this key, or wrong prefix separator (`_` vs `-`) | Run `doctor --profile ...` to inspect `/v1/models` and match exact model IDs |
| `403 forbidden` (bare) or `{"detail":"Not Found"}` | **Protocol mismatch**: OpenAI payload sent to Anthropic endpoint, or vice versa | Verify Claude Code uses `<anthropic>` (no `/v1`), OpenCode uses `<anthropic>/v1`, Codex uses `<openai>/v1` |
| `503 No available accounts` | Discount/shared account pool temporarily exhausted | Run `ccswitch_craft.py switch --profile <profile> --tier upstream` or switch card in CC Switch |
| Timeout / TLS failure on gateway host | Proxy TUN Fake-IP (`198.18.0.x`) hijacked DNS | Add `DOMAIN-SUFFIX,<domain>,DIRECT` and `fake-ip-filter: '+.<domain>'`, reload TUN, re-run `doctor` |
| CC Switch edits revert after closing app | Edited `settings.json` or `cc-switch.db` while CC Switch was running | Quit CC Switch completely (`Cmd + Q`) first; CLI blocks live writes by default unless `--force` |
| CC Switch red error card: `meta 无法解析: missing field 'language'` | Incomplete `usage_script` object written into `providers.meta` | Omit `usage_script` (`{"commonConfigEnabled": true}`) or re-run `apply` / `codex` (auto-sanitizes) |
| CC Switch card shows red `HTTP 403 Forbidden` on quota/balance check | `meta.usage_script` queries `/user/balance`, which custom gateways don't expose | Set `"disableBalanceQuery": true` (default) and re-run `apply --targets ccswitch` |
| Codex new chats show **"Custom High" (`自定义 高`)** instead of model name | `.codex-global-state.sqlite` has `composer-model-picker-selection-mode-v1 = "default"` | Click the picker once and explicitly select your model (NOT `Default`) so Codex flips mode to `"model"` |
| Codex Desktop Send button (`↑`) disabled vs. Voice Input (`🎤`) missing | `requires_openai_auth = true` enables `🎤` but hard-locks `↑` when personal ChatGPT quota is 0% | Keep `requires_openai_auth = false` while personal quota is 0% (use OS dictation); switch to `true` once personal quota > 0% |
| Codex ignores `experimental_bearer_token` | Placed at top level of `~/.codex/config.toml` instead of `[model_providers.<key>]` | Move inside `[model_providers.custom]` or re-run `ccswitch_craft.py codex` (`doctor` flags this automatically) |
| VS Code repeatedly asks *"Trust this folder in Claude Code?"* | Empty windows default `cwd=$HOME` (`session_only` on UI write) + isolated `.claude.json` lacks `~/.claude.json` trust records | Run `apply --targets vscode --sync-trust` (sets `"window.restoreWindows": "folders"`, optionally `--seed-home-trust`), then `Cmd+Q` restart VS Code |
| VS Code *Recent sessions* still lists Claude Desktop history from `~/.claude` | Extension Host reads `process.env.CLAUDE_CONFIG_DIR` at launch, not `claudeCode.environmentVariables` | Re-run `apply --targets vscode` (installs `VSCODE_RESOLVING_ENVIRONMENT=1` hook in `~/.zshrc` with no duplicate `.app` icon), then `Cmd+Q` and reopen VS Code |
| VS Code still asks to log in to Anthropic | Missing `CLAUDE_CONFIG_DIR` / `claudeCode.disableLoginPrompt`, or missing `hasCompletedOnboarding: true` | Re-run `apply --targets ccswitch,vscode` and reload VS Code |
| `Claude Shield` kills VS Code `claude` (`SIGKILL`) | `claude-shield-core < v5.1.18` lacks fail-closed custom gateway exemption | Run `doctor --profile ...` to confirm version, upgrade Claude Shield to `v5.1.18+`, restart daemon |
| `ValueError: Refusing to write to official Claude directory` | L1 safety guard prevented overwriting `~/.claude` | Set `isolatedClaudeDir` to a dedicated path such as `~/.claude-ccswitch` |
