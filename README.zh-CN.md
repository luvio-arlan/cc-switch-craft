<h1 align="center">cc-switch-craft</h1>

<p align="center">
  <strong>极简侧栏 · 物理隔离 · 直连优先 · 官方命名 · CC Switch 统一托管</strong><br/>
  <sub>一站式 CC Switch 4.0.x、VS Code Claude Code、Codex 与 OpenCode 自定义/折扣网关配置 Agent Skill 及零依赖 Python CLI，100% 不碰个人 <code>~/.claude/</code>。</sub>
</p>

<p align="center">
  <a href="./README.md">English</a> ·
  <strong>简体中文</strong> ·
  <a href="./SKILL.md">SKILL.md</a> ·
  <a href="https://github.com/luvio-arlan/cc-switch-craft/actions/workflows/ci.yml"><img src="https://github.com/luvio-arlan/cc-switch-craft/actions/workflows/ci.yml/badge.svg" alt="CI" valign="middle" /></a> ·
  <code>Zero-Dep Python 3.8+</code> · <code>MIT</code>
</p>

---

## 为什么做这个项目

用 **CC Switch（4.0.x）** 搭配 **VS Code Claude Code**、**Codex（CLI + 桌面端）** 与 **OpenCode** 接入自定义/折扣 AI 网关时，经常踩到以下隐蔽暗坑：

1. **个人订阅串号 & VS Code 历史记录污染**：把网关写进 `~/.claude/` 会影响 Claude Desktop 与个人订阅防护（如 Claude Shield）；且 VS Code Extension Host 默认读 `~/.claude/projects/`，需要通过 `VSCODE_RESOLVING_ENVIRONMENT=1` 钩子隔离（无需生成重复的 `.app` 图标）。
2. **VS Code 隔离 `CLAUDE_CONFIG_DIR` 下反复弹出 Claude Code 信任窗**：空白窗口默认 `cwd=$HOME`，而新版 Claude Code 拒绝持久化 `$HOME` 的弹窗授权（`session_only`），叠加 `~/.claude-ccswitch/.claude.json` 与 `~/.claude.json` 隔离导致循环弹窗。通过 `"window.restoreWindows": "folders"` + L1 `claudeProcessWrapper`（`$HOME` 下强制 `--setting-sources=user`）+ `--sync-trust` 根治。
3. **侧栏臃肿 & 改配置被覆盖**：开着 CC Switch 改 `settings.json` 或 `cc-switch.db` 退出时会被内存旧状态覆盖；CLI 默认拦截运行中写入。
4. **数据库 `meta` 报红 & 余额 `403`**：残缺 `usage_script` 会触发 Rust serde `missing field 'language'` 报错，不支持 `/user/balance` 的网关还会误报 `403`。
5. **Codex 自定义供应商暗坑**：切到 `custom` 后丢失新模型、点「默认」回退旧模型、每次新对话显示「自定义 高」、顶层 `experimental_bearer_token` 被忽略，以及个人额度归零时 `requires_openai_auth = true` 锁死发送按钮 `↑`。
6. **协议路径混用 & TUN Fake-IP 拦截**：混用 `/anthropic`、`/anthropic/v1`、`/openai/v1`，或网关域名被代理软件解析为 `198.18.0.0/15` 假 IP。

`cc-switch-craft` 已全面整合原 `agent-gateway-kit` 的多工具物理隔离、折扣/上游双档切换与 OpenCode 无头编码副手能力，沉淀为 **一份通用 Agent Skill（[SKILL.md](./SKILL.md) + `references/`）** 和 **一个零依赖 Python CLI（`scripts/ccswitch_craft.py`）**。

---

## 快速上手

### 1. 一键安装为全局 Agent Skill

```sh
curl -fsSL https://raw.githubusercontent.com/luvio-arlan/cc-switch-craft/main/install.sh | sh
# 或在本地仓库执行（支持 --agent / --all / --project / --link / --uninstall / --dry-run）：
./install.sh --all
```

### 2. 使用零依赖 CLI 一键配置

先 **彻底退出 CC Switch（`Cmd + Q`）**，然后执行：

```sh
# 1. 生成本地配置文件（不含明文 Key，已 gitignore）
python3 scripts/ccswitch_craft.py init --output ~/.config/cc-switch-craft/profile.json

# 2. 精简 CC Switch 侧栏，只保留常用 4 个应用
python3 scripts/ccswitch_craft.py sidebar --keep claude claude-desktop codex opencode

# 3. 通过环境变量传入 API Key（永不落库、永不回显），先 dry-run 预览
export CUSTOM_GATEWAY_API_KEY="YOUR_API_KEY"
python3 scripts/ccswitch_craft.py apply --profile ~/.config/cc-switch-craft/profile.json --targets all --dry-run

# 4. 一键配置 CC Switch + 隔离目录 ~/.claude-ccswitch + VS Code + OpenCode + Codex
python3 scripts/ccswitch_craft.py apply \
  --profile ~/.config/cc-switch-craft/profile.json \
  --targets all --sync-trust --open-workspace ~/workspace

# 5. 折扣池 503 时一键切到上游兜底
python3 scripts/ccswitch_craft.py switch --profile ~/.config/cc-switch-craft/profile.json --tier upstream

# 6. 一键只读体检（隔离边界、DB meta、Codex TOML、Claude Shield 版本、Fake-IP、/v1/models）
python3 scripts/ccswitch_craft.py doctor --profile ~/.config/cc-switch-craft/profile.json
```

---

## 核心规范与设计精华

| 维度 | 默认标准 |
| :--- | :--- |
| **物理目录隔离（L1）** | 硬拦截写入 `~/.claude/`；CC Switch 与 VS Code 统一指向 `~/.claude-ccswitch`，密钥文件 `0600` 权限 + 自动备份 |
| **VS Code L1 包装与历史隔离** | 自动部署 `claude-gateway-wrapper.sh`（锁定 `CLAUDE_CONFIG_DIR`、清理代理变量、防护 `$HOME`）、写入 `VSCODE_RESOLVING_ENVIRONMENT=1` shell 钩子（零多余 `.app` 图标）、设 `"window.restoreWindows": "folders"` 并支持 `--sync-trust` |
| **双档路由 & 6 角色映射** | 折扣池 / 上游兜底一键切换（`switch --tier`），6 角色 Claude 映射按需加 `[1m]`，默认关闭遥测与自动更新 |
| **侧栏精简 & 数据库安全** | 默认保留 `claude`、`claude-desktop`、`codex`、`opencode`；运行中自动拦截防覆盖；自动清理残缺 `usage_script` |
| **Codex 原生目录托管** | 写入 CC Switch 原生 `settings_config.modelCatalog` 与官方标准命名；`experimental_bearer_token` 写在 `[model_providers.custom]` 内，不碰 `~/.codex/auth.json`；默认 `requires_openai_auth = false`（个人额度 > 0% 时可切回 `true` 恢复麦克风 `🎤`） |
| **全链路体检** | `doctor` 覆盖隔离检查、DB meta、Codex TOML、`claude-shield-core >= 5.1.18`、Fake-IP（`198.18.0.0/15`）及 `/v1/models` 活检 |
| **OpenCode 无头编码副手** | 内置 `references/wingman-playbook.md`，支持按复杂度路由模型与 `--worktree` 并行重构 |

---

## 本地校验

```sh
./scripts/verify.sh
```

## 开源协议

MIT
