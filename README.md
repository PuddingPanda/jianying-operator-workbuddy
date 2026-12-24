# Jianying Operator — WorkBuddy Edition

本地剪映专业版（Windows）操作插件，面向 **WorkBuddy** 接入。`project.json` 是唯一事实源，剪映草稿只是编译产物；WorkBuddy 通过 stdio MCP 代理连接本机单例守护进程，由守护进程串行执行剪映 UI 操作与草稿管理。全程不调用剪映智能助手，不消耗剪映账号积分。

本仓库是「按三端拆分」后的 WorkBuddy 版本，内核完整、可独立安装运行；豆包工作与 DSH 版本见文末。

## 功能

- **工程模型**：`project.json` 版本化存储（revision、diff、rollback），画布、轨道、片段入出点、变速、音量、淡入淡出、字幕样式、关键帧、特效、转场均为结构化字段。
- **确认门禁**：五个确认点（`task_goal` / `materials` / `edit_plan` / `polish_plan` / `export`）；标准模式为默认，快速模式必须 `enabled_by_user=true` 才允许开启；编译要求前三点确认，导出要求五点全部确认。
- **草稿编译**：基于 `pyJianYingDraft==0.3.1` 生成**新建明文草稿**，支持 V1/V2 视频轨、A1/A2 音频轨、T1 文本轨及画中画变换、关键帧、淡入淡出、实测白名单内的转场和特效。
- **剪映 UI 自动化**：激活首页、打开新草稿、关闭编辑器、触发导出对话框、设置导出目录与文件名、识别文件夹选择器、读取导出校验结果。
- **逐素材模型分析**：确认点②后对每个素材逐个调用 `jy_asset_prepare_analysis` 做本机技术解析（元数据、镜头切分、代表帧、响度/静音、文本预览），工具 MCP content 附带代表帧 `image` 内容块，宿主多模态模型逐帧查看后调用 `jy_asset_record_analysis` 写回详细描述（summary、tags、subjects、actions、setting、shot_types、camera_motion、mood、quality、segments、suggested_role、risks、on_screen_text）；只做技术解析或缺少描述的素材会被编译门禁阻断。
- **资源与能力探测**：检测剪映安装目录与版本、草稿根目录、剪映进程、ffmpeg/ffprobe、本机实测资源目录；对非 12.1.x 版本、加密草稿、被占用草稿、缺失/无权限素材返回确定性错误。
- **操作账本与证据**：每次调用记录到 SQLite 账本；打开/导出保存截图证据、文件大小与 SHA-256；支持导出后 ffprobe 与响度校验。
- **无窗口运行**：Windows 下守护进程与 MCP stdio 代理优先使用 `pythonw.exe` 并带 `CREATE_NO_WINDOW`，不弹出黑色控制台窗口；守护进程默认 1800 秒无活动自动退出（`JY_DAEMON_IDLE_TIMEOUT_S` 可调，0 为禁用）；安装脚本写入宿主配置时自动选择 `pythonw.exe`。
- **本地配音**：`jy_audio_tts` 调用 Windows 内置 SAPI 中文语音（Huihui/Yaoyao/Kangkang 等）生成 WAV，用于用户未提供配音且确认需要配音的场景；覆盖已有文件默认拒绝。
- **全功能覆盖与创作规范**：Skill 规定白名单外特效/转场/模板等由宿主 Windows 界面操作（点击、双击、右键、拖拽、截图）完成；文案/口播稿由宿主模型基于逐素材分析并联网检索创作；缺省配乐由用户提供或宿主音乐生成/免版权搜索（需确认授权）。
- **WorkBuddy 接入壳**：MCP 配置模板、统一 Agent Skill、安全安装脚本与工具契约空跑脚本。

## 环境要求

- Windows 10/11（依赖 Windows UIA、剪贴板、`taskkill` 等本机能力）
- 剪映专业版 **12.1.x**，已实测基线 `12.1.0.15067`；其他 12.1.x 标记 `baseline_verified=false`，需重新执行探针；其他版本会被 `VERSION_UNSUPPORTED` 拒绝
- Python **3.10**（`pyJianYingDraft 0.3.1` 的兼容环境）
- 剪映自带 `ffmpeg.exe` / `ffprobe.exe`（位于 JianyingPro.exe 同级目录时会自动使用，否则回退 `PATH`）

## 安装

```powershell
git clone https://github.com/PuddingPanda/jianying-operator-workbuddy.git
cd jianying-operator-workbuddy

py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 先演练，确认将写入的路径与条目
python host_integration\install.py

# 备份并合并 ~/.workbuddy/mcp.json 的 mcpServers.jianying-operator，同时安装 Skill
python host_integration\install.py --apply
```

安装脚本只增改 `mcpServers["jianying-operator"]`，保留 WorkBuddy 原有连接器条目；写入前在同目录生成 `*.bak-jianying-operator-<时间>` 备份，读回校验后退出，不打印任何原配置值或凭据。

完成后**完全退出并重启 WorkBuddy**，在连接器/MCP 工具列表中确认出现 30 个 `jy_*` 工具，并确认 `jianying-operator` Skill 已加载。

### 手动配置

`host_integration/mcp.template.json` 的占位符含义：

- `{{PYTHON}}`：已安装依赖的 Python 解释器绝对路径（建议 `.venv\Scripts\python.exe`）
- `{{OPERATOR_ROOT}}`：本仓库根目录绝对路径
- `{{DATA_DIR}}`：运行数据目录，默认 `%LOCALAPPDATA%\JianyingOperator`

三端共享同一个 `DATA_DIR` 即可接力项目与操作账本。MCP 配置示例（WorkBuddy `mcp.json`）：

```json
{
  "mcpServers": {
    "jianying-operator": {
      "type": "stdio",
      "command": "<PYTHON>",
      "args": ["-m", "jianying_operator.mcp_server", "--data-dir", "<DATA_DIR>", "--client", "workbuddy"],
      "env": {"PYTHONPATH": "<OPERATOR_ROOT>", "PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

## 使用

首次在新会话中直接描述需求即可；Agent 应按 Skill 先给能力说明与「必需 / 非必需」信息清单，再按五个确认点逐一复述确认。也可以直接使用 CLI / MCP 工具调试：

```powershell
# 环境与 30 个工具
python -m jianying_operator.cli tools
python -m jianying_operator.cli call jy_get_capabilities "{}"

# 启动 stdio MCP 代理（由 WorkBuddy 自动启动；也可手动验证）
python -m jianying_operator.mcp_server --data-dir "$env:LOCALAPPDATA\JianyingOperator" --client manual

# 守护进程状态 / 停止
python -m jianying_operator.cli health
python -m jianying_operator.cli shutdown
```

典型工具流程：`jy_get_capabilities` → `jy_project_create` → 确认点②后逐个素材 `jy_asset_prepare_analysis` → 宿主模型逐帧查看（L3 授权）→ `jy_asset_record_analysis` → `jy_project_add_track` / `jy_project_add_video_clip` / `jy_project_add_audio_clip` / `jy_project_add_text_clip` → `jy_project_confirm` ×3 → `jy_project_validate` → `jy_draft_compile` → `jy_draft_open` → 精修确认 + `jy_project_add_effect` / `jy_project_add_transition` / `jy_project_add_keyframe` → 重新编译 → `jy_export_video` → `jy_validate_export` / `jy_measure_loudness`。

## 测试与契约空跑

```powershell
# 全部单元/集成测试（测试用 ffmpeg 现场合成临时素材，不依赖二进制夹具）
python -m unittest discover -s tests -p "test_*.py" -v

# WorkBuddy 模板 → 真实 stdio MCP 进程的契约空跑
python host_integration\contract_smoke.py
```

测试覆盖：project.json 生命周期与回滚、逐个素材模型分析与编译门禁、本机 SAPI 配音生成与覆盖拒绝、五确认点导出闸门、单例守护进程与 MCP stdio 协议、素材缺失、无权限、加密草稿、版本不符、`.locked` 冲突、并发调用串行化，以及 Skill 规则与工具契约一致性。

## 目录结构

```text
jianying_operator/         内核：模型、存储、编译、UI 自动化、服务、守护进程、RPC、MCP、CLI
resources/catalog.json     本机实测资源白名单（当前：转场「叠化」、特效「模糊」、字体空）
host_integration/
  mcp.template.json        WorkBuddy MCP 配置模板
  skill/jianying-operator/SKILL.md  Agent 行为规范
  install.py               安全合并 WorkBuddy 配置与安装 Skill
  contract_smoke.py        单端工具契约空跑
tests/                     自动化测试（fixtures 由 ffmpeg 本地合成）
```

## 隐私与安全边界

- 原始素材只读、不上传、不出本机；发往云端模型的代表帧/截图属于 L3，必须先取得用户单独同意（快速模式也不可跳过）。
- 覆盖已有文件、删除类操作同样不可被快速模式跳过。
- 不读取、不输出、不落盘任何 API Key / MCP 凭据。
- 不破解现有加密草稿；MVP 只做「新建明文草稿 → 剪映打开 → 预览 → 导出」。剪映 12.1.0 打开明文草稿后会将其改写为密文，再次打开/导出前必须从 `project.json` 重新编译（`replace=true`，旧草稿自动备份）。
- 不调用剪映智能助手或官方付费链路，不改动官方连接器配置。

## 已知限制

- 已验证的 UI 坐标与自动导出流程基于剪映 12.1.0.15067（1080p H.264 MP4）；升级版本需重跑第 0 阶段探针。
- 当前已验证一个旗舰场景：口播竖屏 + 3 段 B-roll 画中画；旅行横屏卡点、图文混剪、字体与更多特效/转场尚未纳入白名单。
- 现有加密草稿不支持读写；`videoeditor.dll` 桥接属于实验方向，不在核心依赖内。
- Skill 中的首次响应、候选项、复述确认与快速模式触发属于宿主模型行为；内核可确定性拒绝未授权快速模式和未确认的编译/导出，但完整 Agent 行为需在 WorkBuddy 会话中验收。

## 三端版本

- WorkBuddy：https://github.com/PuddingPanda/jianying-operator-workbuddy
- 豆包工作：https://github.com/PuddingPanda/jianying-operator-doubao-work
- DSH：https://github.com/PuddingPanda/jianying-operator-dsh

当前仓库：**WorkBuddy Edition**（https://github.com/PuddingPanda/jianying-operator-workbuddy）
