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

用 **CC Switch（4.0.x）** 管理 **Codex（CLI + 桌面端）**、Claude Code 与 OpenCode 接入自定义/折扣 AI 网关时，经常踩到以下 6 个隐蔽坑：

1. **侧栏臃肿 & 改配置被覆盖**：默认显示十几个用不到的应用；如果开着 CC Switch 直接改 `settings.json` 或 `cc-switch.db`，退出时会被内存旧状态覆盖。
2. **数据库 `meta` 报红无法读取**：在 `providers.meta` 写入不完整的 `usage_script`（缺少 `language` / `code`），CC Switch 会直接报错 `meta 无法解析` 并禁用卡片。
3. **切到自定义供应商后选不到新模型 / 点默认掉回旧模型**：切到 `model_provider = "custom"` 后，Codex 不再拉取在线模型列表，而是退回内置旧列表，点「默认」甚至会把 `config.toml` 覆盖成旧模型。
4. **每次新对话显示「自定义 高」而非模型名**：Codex 桌面端在 `.codex-global-state.sqlite` 里记录了 `composer-model-picker-selection-mode-v1`，停在 `"default"` 时就会显示 `自定义`，而不是实际模型的官方名称。
5. **命名杂乱 & 多余兜底卡**：模型显示名带一堆括号后缀很丑，放着正价兜底卡又容易误点多花钱。
6. **顶层 Token 失效 & TUN Fake-IP 拦截**：Codex 会忽略顶层 `experimental_bearer_token`；代理软件的 `198.18.0.0/15` Fake-IP 会导致直连网关超时。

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
| **认证与语音安全** | `experimental_bearer_token` 写在 `[model_providers.custom]` 内，默认保持 `requires_openai_auth = true`，不覆盖 `~/.codex/auth.json` 且保留桌面端语音输入（麦克风） |
| **数据库安全** | `providers.meta` 使用干净的 `{"commonConfigEnabled": true}`，杜绝残缺 `usage_script` 导致解析报错 |
| **零敏感泄露** | API Key 仅通过环境变量读取且绝不回显；内置测试与 CI 自动校验无敏感信息 |

---

## 常见问题速查

- **新对话仍显示「自定义 高」**：点一下「自定义 高」，在下拉列表里显式点选 `GPT-6.3 Astra`（不要点最上面的「默认」），Codex 会把选择模式切为 `"model"` 并记住。旧对话如果原本跑在别的模型 ID 上，也会显示「自定义」，切一下模型即可。
- **桌面端“语音输入按钮消失” vs “额度已用完横幅”**：语音输入（麦克风）依赖 ChatGPT 账号登录态（`requires_openai_auth = true`）。若设为 `false` 虽能隐藏个人额度横幅，但会让 `account/read` 返回空并导致语音按钮消失；推荐保持 `requires_openai_auth = true`（横幅仅作展示、不影响实际走自定义网关，个人额度重置后自动消失）。
- **网关连不上 / 握手超时**：运行 `python3 scripts/ccswitch_craft.py doctor` 检查域名是否被代理软件解析为 `198.18.0.x` Fake-IP，若是则将网关域名加入 `DIRECT` 与 `fake-ip-filter`。

---

## 本地测试

```bash
python3 -m unittest discover -s tests -v
```

## 开源协议

MIT
