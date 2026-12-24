# WorkBuddy 接入壳

## 文件

- `mcp.template.json`：WorkBuddy `mcp.json` 的 `mcpServers` 条目模板（stdio）。
- `skill/jianying-operator/SKILL.md`：Agent 行为规范（第 0 步首响、五确认点、快速模式三红线、隐私分级、不假成功）。
- `install.py`：默认 dry-run；`--apply` 时备份并合并 `~/.workbuddy/mcp.json` 的 `mcpServers.jianying-operator`，并安装 `~/.workbuddy/skills/jianying-operator/SKILL.md`。保留原有其他连接器，不输出任何原配置值或凭据。
- `contract_smoke.py`：把模板占位符替换为当前 Python、仓库根目录和临时数据目录，真实拉起 stdio MCP 代理并验证初始化、30 工具、能力探测、项目往返和快速模式门禁。

## 命令

```powershell
# 演练 / 安装
python host_integration\install.py
python host_integration\install.py --apply

# 契约空跑
python host_integration\contract_smoke.py

# 可选：渲染不含运行的本地模板（gitignore）
python host_integration\install.py --apply  # 已包含渲染进 WorkBuddy 配置
```

## 手工验证清单

1. 重启 WorkBuddy，确认连接器 `jianying-operator` 已加载且工具数为 30。
2. 确认点②后 Agent 应逐个素材调用 `jy_asset_prepare_analysis`，征得 L3 授权后由模型逐帧查看并调用 `jy_asset_record_analysis` 写入详细描述；未完成前不得进入剪辑方案或编译。
3. 新会话输入「用剪映 Operator 剪一个口播竖屏视频」：第一条回复应包含能力说明与必需/非必需信息清单，并只追问缺失的必需项。
4. 确认点应展示 2～3 个候选 +「不调整」+「自行输入」；用户回答后先复述再请确认；未确认前不出现写操作。
5. 用户未明确要求时 Agent 不得启用快速模式；即使启用，覆盖已有文件、云端发帧、删除三类红线仍必须单独确认。
6. 用 `jy_get_operation_log` 或 CLI `call jy_get_operation_log` 核对操作账本。
7. 重启宿主后确认任务管理器/桌面没有多余的黑色 `python.exe` 控制台窗口；关闭宿主约 30 分钟后守护进程自动退出。
8. 用「生成一段配音」场景确认 Agent 调用 `jy_audio_tts` 生成 WAV 并登记为音频素材；缺文案/配乐时按 Skill 给候选，不静默跳过。
9. 用「在剪映里加一个模板/特效」场景确认 Agent 先确认再用宿主 Windows 点击/双击/右键/拖拽完成并截图验证，不伪造成功。

## 说明

- `install.py` 渲染模板时在 Windows 上自动把 `{{PYTHON}}` 替换为同目录的 `pythonw.exe`（存在时），避免宿主拉起 stdio MCP 代理时出现可见控制台窗口；守护进程同样使用 `pythonw.exe` + `CREATE_NO_WINDOW`，并在 1800 秒无活动后自动退出（环境变量 `JY_DAEMON_IDLE_TIMEOUT_S` 可调）。手工复制模板时请自行把 `command` 指向 `.venv\Scripts\pythonw.exe`。

WorkBuddy 的工具加载状态需要重启后在其连接器 UI 确认；本仓库的 `contract_smoke.py` 证明模板解析出的启动命令与 MCP 协议可用，不代替宿主 UI 内的加载与 Agent 对话验收。