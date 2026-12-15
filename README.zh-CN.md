<h1 align="center">cc-switch-craft</h1>

<p align="center">
  <strong>极简侧栏 · 直连优先 · 官方命名 · CC Switch 统一托管</strong><br/>
  <sub>通用的 CC Switch 4.0.x 与 Codex 自定义网关配置 Agent Skill 及零依赖 Python CLI，彻底避开界面、数据库与认证暗坑。</sub>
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

用 **CC Switch（4.0.x）** 管理 **Codex（CLI + 桌面端）**、**VS Code Claude Code** 与 OpenCode 接入自定义/折扣 AI 网关时，经常踩到以下 7 个隐蔽坑：

1. **侧栏臃肿 & 改配置被覆盖**：默认显示十几个用不到的应用；如果开着 CC Switch 直接改 `settings.json` 或 `cc-switch.db`，退出时会被内存旧状态覆盖。
2. **数据库 `meta` 报红无法读取**：在 `providers.meta` 写入不完整的 `usage_script`（缺少 `language` / `code`），CC Switch 会直接报错 `meta 无法解析` 并禁用卡片。
3. **切到自定义供应商后选不到新模型 / 点默认掉回旧模型**：切到 `model_provider = "custom"` 后，Codex 不再拉取在线模型列表，而是退回内置旧列表，点「默认」甚至会把 `config.toml` 覆盖成旧模型。
4. **每次新对话显示「自定义 高」而非模型名**：Codex 桌面端在 `.codex-global-state.sqlite` 里记录了 `composer-model-picker-selection-mode-v1`，停在 `"default"` 时就会显示 `自定义`，而不是实际模型的官方名称。
5. **命名杂乱 & 多余兜底卡**：模型显示名带一堆括号后缀很丑，放着正价兜底卡又容易误点多花钱。
6. **顶层 Token 失效 & TUN Fake-IP 拦截**：Codex 会忽略顶层 `experimental_bearer_token`；代理软件的 `198.18.0.0/15` Fake-IP 会导致直连网关超时。
7. **VS Code 隔离 `CLAUDE_CONFIG_DIR` 下反复弹出 Claude Code 信任窗**：新版 Claude Code（`2.1.346+`）启动强制校验目录信任；VS Code 打开空白窗口时默认 `cwd=$HOME`，而 Claude Code 拒绝从弹窗持久化保存 `$HOME` 的信任（`session_only`），叠加 `~/.claude-ccswitch/.claude.json` 与 `~/.claude.json` 隔离，导致每次打开都重复弹窗。

`cc-switch-craft` 把这些实战经验沉淀为 **一份通用 Agent Skill（[SKILL.md](./SKILL.md)）** 和 **一个零依赖 Python CLI（`scripts/ccswitch_craft.py`）**，不含任何公司或私人信息，换机器或随时复用都能一键到位。

---

## 快速上手

### 1. 一键安装为全局 Agent Skill（Antigravity / Claude Code / Codex）

```bash
git clone https://github.com/luvio-arlan/cc-switch-craft.git
cd cc-switch-craft
./install.sh
```

安装后，直接对你的 AI 编程助手说“按 `cc-switch-craft` 配置 CC Switch 和 Codex”即可自动按规范执行。

### 2. 使用零依赖 CLI 直接配置

先 **彻底退出 CC Switch（`Cmd + Q`）**，然后执行：

```bash
# 1. 精简 CC Switch 侧栏，只保留常用 4 个应用
python3 scripts/ccswitch_craft.py sidebar --keep claude claude-desktop codex opencode

# 2. 复制通用模板为本地 profile.json（已在 .gitignore 中忽略，不会误提交）
cp profile.example.json profile.json
# 按需修改 profile.json 中的 base_url 与模型列表（保持官方标准显示名）

# 3. 通过环境变量传入 API Key（永不落库到仓库、永不打印）
export CUSTOM_GATEWAY_API_KEY="YOUR_API_KEY"

# 4. 写入 CC Switch 原生 modelCatalog + 直连 Codex 卡片 + 更新 ~/.codex/config.toml
python3 scripts/ccswitch_craft.py codex --profile profile.json

# 5. 一键体检：校验数据库 meta、Codex TOML 结构、DNS Fake-IP 状态
python3 scripts/ccswitch_craft.py doctor
```

完成后重新打开 CC Switch，并彻底重启 Codex（`Cmd + Q`）。首次在 Codex 桌面端右下角点开模型选择器，**显式点一次你的主力模型（如 `GPT-6.3 Astra`，不要点「默认」）**，此后每次新对话都会直接显示模型名而非「自定义 高」。

---

## 核心规范与设计精华

| 维度 | 默认标准 |
| :--- | :--- |
| **侧栏精简（`visibleApps`）** | 默认只保留 `claude`、`claude-desktop`、`codex`、`opencode`，其余隐藏；运行中自动拦截防覆盖 |
| **接入模式** | 统一走 **直连（Direct）**，不开启冗余本地代理路由 |
| **CC Switch 统一托管** | 写入 `settings_config.modelCatalog`，由 CC Switch 原生维护模型列表，随时一键切回官方 |
| **模型命名与精简** | 采用官方标准命名（如 `GPT-6.3 Astra`、`Gemini 4 Neon`、`Gemini 4 Hydrogen`），无多余后缀、剔除不想用的旧模型 |
| **认证与语音权衡** | `experimental_bearer_token` 写在 `[model_providers.custom]` 内，不覆盖 `~/.codex/auth.json`；默认 `requires_openai_auth = false` 防止个人额度归零锁死发送按钮（待个人额度重置 > 0% 后可改回 `true` 同时恢复内置麦克风 `🎤`） |
| **数据库安全** | `providers.meta` 使用干净的 `{"commonConfigEnabled": true}`，杜绝残缺 `usage_script` 导致解析报错 |
| **零敏感泄露** | API Key 仅通过环境变量读取且绝不回显；内置测试与 CI 自动校验无敏感信息 |

---

## 常见问题速查

- **新对话仍显示「自定义 高」**：点一下「自定义 高」，在下拉列表里显式点选 `GPT-6.3 Astra`（不要点最上面的「默认」），Codex 会把选择模式切为 `"model"` 并记住。旧对话如果原本跑在别的模型 ID 上，也会显示「自定义」，切一下模型即可。
- **桌面端“发送按钮置灰锁死” vs “语音输入按钮消失”**：这是 Codex 桌面端绑定的权衡。设 `requires_openai_auth = true` 会保留内置麦克风 `🎤`，但如果个人账号额度已归零（0%），桌面端 UI 会直接把发送按钮 `↑` 锁死置灰；此时必须先设为 `false` 解锁发送（用系统听写代替），等个人额度重置（> 0%）后再切回 `true`，后续请求全走自定义网关不再扣个人额度，即可同时拥有语音输入和正常发送。
- **VS Code 每次打开都弹 `Trust this folder in Claude Code?`（点了 Trust 下次还弹）**：
  - **原因**：① VS Code 开了 `"window.restoreWindows": "all"` 或新建空白窗口时，右侧 Claude Code 面板会以家目录 `$HOME` 自动拉起，而新版 Claude Code 硬编码不持久化保存 `$HOME` 的弹窗授权（日志见 `workspaceTrust recorded nothing (session_only)`）；② 若 VS Code 通过 `CLAUDE_CONFIG_DIR=~/.claude-ccswitch` 做了配置隔离，它读取 `~/.claude-ccswitch/.claude.json` 而非旧的 `~/.claude.json`，老项目也会重新问一次。
  - **根治（推荐方案）**：① 在 VS Code 用户 `settings.json` 把 `"window.restoreWindows"` 改为 `"folders"`，不再恢复空白窗口；② 备份后将 `~/.claude.json` 里已信任项目的 `hasTrustDialogAccepted: true` 同步到 `~/.claude-ccswitch/.claude.json`，并可一并手动写入 `"$HOME": {"hasTrustDialogAccepted": true}`（Claude CLI 虽不会通过按钮自动写入 `$HOME`，但启动校验时认可手动写入的条目；配合 wrapper 在 `$HOME` 下强制 `--setting-sources=user` 时安全可控）；③ `Cmd + Q` 完全重启 VS Code。
  - **安全说明**：该设置只涉及项目目录内的 `.claude/settings.json` / `.mcp.json` 加载策略，**完全不影响**网络出口代理闸门、内核 `pf` 防旁路等系统/网络层防护工具（如 Claude Shield）；VS Code 原生 `security.workspace.trust.enabled` 建议继续保持开启以拦截陌生开源仓库。
- **网关连不上 / 握手超时**：运行 `python3 scripts/ccswitch_craft.py doctor` 检查域名是否被代理软件解析为 `198.18.0.x` Fake-IP，若是则将网关域名加入 `DIRECT` 与 `fake-ip-filter`。

---

## 本地测试

```bash
python3 -m unittest discover -s tests -v
```

## 开源协议

MIT
