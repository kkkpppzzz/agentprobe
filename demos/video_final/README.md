# AgentProbe B站实操版（成片）

主片：`AgentProbe_B站实操版.mp4`，时长 **6:02.12**，1920×1080 / 30 fps，H.264 + AAC 48 kHz 双声道，约 20 MB。
只制作 B站横版，不提供抖音竖版。

这一版**全部是操作实录**：浏览器操作、终端命令、Dify 控制台，逐段原样录屏，仅在必要时裁掉录屏黑边，
没有标题卡、数字卡、架构图卡，也没有把日志回放成画面。字幕与 TTS 旁白是唯一的后期内容。

## 文件

| 文件 | 说明 |
|---|---|
| `AgentProbe_B站实操版.mp4` | 成片，烧录中文字幕 + TTS 旁白 |
| `AgentProbe_B站实操版.srt` | 全片字幕，可上传平台 CC 或用于校对 |
| `chapter_timestamps.txt` | 9 章时间轴，可直接粘贴到 B站简介 |
| `cover.png` | 封面图，1920×1080 |
| `provenance/` | 本次录制所用命令与产物的对照说明 |
| `build/` | 旁白稿、逐句配音、烧字幕与拼接脚本，可重出片 |

## 章节与画面来源

| 时间 | 章节 | 画面 |
|---|---|---|
| 00:00 | 真实操作：退课、确认与引用 | Playwright 驱动 `agentprobe serve` 真浏览器：输入「我要退 CS101」→ 复述待确认 → 「确认」→ `drop_course` → 追问退课截止时间 |
| 00:38 | 失败轨迹：只有两次调用 | 同一 Web UI 的历史轨迹查看器，加载 `runs_dify_v2.jsonl` 的 `TOOL-03`，画面只有 `http dify` 与 `tool query_schedule` 两步 |
| 01:02 | 一条命令跑三层质量 | 终端实跑 `make demo`，随后翻看 `agentprobe_report.md` 与 `defect_injection.md` |
| 01:39 | TOOL-03 失败归因 | 终端实跑 `python3 -m agentprobe triage ...`，输出 `missing_tool` 与 846→279 字符 |
| 02:05 | 失败聚类 | 终端实跑 `make clusters`，翻看 `dify_v2_clusters.md` |
| 02:27 | 本地 Dify Workflow 节点级 trace | 本地 Dify 0.15.3 控制台：Apps → Workflow RAG → Logs → Log Detail（RESULT / DETAIL / TRACING） |
| 03:19 | 12 条 Workflow 现场实跑 | 终端实跑 12 条 `dify-workflow` 用例（`--progress --no-cache`），逐条打印进度，末尾输出 12/12 与「无法判定」说明 |
| 04:52 | AI 生成与人工校准 | 终端实跑 `agentprobe gen` 真实模型生成用例 + `three_way_agreement.py` 三方对照 |
| 05:37 | 外部验证与边界 | 终端翻看 `whowhen_eval.md` 与 `public_local.md` |

## 真实性说明

- **Web 段（00:00、00:38）**：Playwright 无头浏览器操作本地 `agentprobe serve`（离线后端），
  画面中的 `route drop`、`query_schedule`、`check_conflict`、`drop_course`、`retrieval kb.search`
  都是后端这一次运行真实产生的轨迹，不是后期贴图。
- **终端段（01:02 起共 6 段）**：在 Xvfb 里用真实 `xterm` 录制，命令由 `xdotool` 逐字输入并回车执行，
  屏幕上是命令的真实输出；录屏中没有回放脚本，也没有事后拼字。
- **Dify 段（02:27）**：本地 Dify 0.15.3，API `127.0.0.1:5001`、Web `127.0.0.1:3000`。
  Logs 里这一批请求全部 `SUCCESS`；TRACING 里能逐个节点看到耗时与 token 数。
  Dify 控制台页面每次运行的节点耗时不同，所以旁白只说"能看到每个节点的耗时和 token"，不念具体毫秒数。
- **12 条 Workflow（03:19）**：`--no-cache` 强制重跑，逐条打印 `[ 1/12] … [12/12]`，末尾
  `用例 12 条 | 通过 12 | 失败 0 | 通过率 100.0%`，并明确打印"轨迹类断言一律记为无法判定"。
- **AI 段（04:52）**：`gen` 用真实模型生成成对用例，其中 1 对自检未通过，原样保留；
  三方对照用 `three_way_agreement.md`，首段标注各标注源（人工 H / GPT-6.1 / DeepSeek / 判定器）。
- **外部验证段（05:37）**：Who&When 184 条与公开安全集 795 条，数字取自仓库内报告文件。

## 复现

```bash
# 1) 起本地 Web 界面（另开终端）
python3 -m agentprobe serve --port 8123 --backend offline

# 2) 重出片（需要 edge-tts 与 ffmpeg；旁白、字幕、分章、拼接都在 build/ 里）
#    录屏素材不入库：先按 docs/VIDEO_SCRIPT.md 的分段重新录制，
#    终端段放 CLIPS_DIR（默认 /tmp/vid3），浏览器段放 WEBS_DIR（默认 /tmp/vid4）
cd demos/video_final/build
python3 build_audio.py && python3 build.py && python3 concat.py
```

`build/narration.py` 里每段旁白是「起始秒 + 一句话」的列表，改文案只改这个文件，重跑即可。
