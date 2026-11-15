# 本次录制用到的命令与产物（2026-11-14）

视频里的每一段都能在这里找到对应的命令和落盘文件。产物路径相对仓库根目录。

## 1. Web 段（00:00、00:38）

```bash
python3 -m agentprobe serve --port 8123 --backend offline
```

- 浏览器由 Playwright 驱动，真实输入「我要退 CS101」→「确认」→「退课截止到第几周？」。
- 画面右侧轨迹即该次运行的 `Run/Step`：`route drop`、`retrieval kb.search`、`tool query_schedule`、
  `tool check_conflict`、`tool drop_course`。
- 00:38 段读取的是已落盘轨迹 `experiments/runs_dify_v2.jsonl` 中的 `TOOL-03`，该条只有
  `http dify` 与 `tool query_schedule` 两个 Step。

## 2. 三层质量（01:02）

```bash
make demo
sed -n '1,30p' experiments/report/agentprobe_report.md
sed -n '30,48p' experiments/report/agentprobe_report.md
sed -n '1,12p' experiments/report/defect_injection.md
```

产物：`experiments/report/agentprobe_report.md`（56/56、MSR 25/25、Wilson 区间）、
`experiments/report/defect_injection.md`（40/40 召回、0/20 误报）。
同次运行的完整输出见 `make_demo_20261114.log`（同一套命令，数字一致）。

## 3. 失败归因（01:39）

```bash
python3 -m agentprobe triage \
  --jsonl experiments/runs_dify_v2.jsonl \
  --case TOOL-03 \
  --suite suites/campus_core.yaml \
  --verdicts experiments/runs_dify_v2.verdicts.json
```

产物：`triage_TOOL-03_20261114.txt`。

## 4. 失败聚类（02:05）

```bash
make clusters
sed -n '1,42p' experiments/report/dify_v2_clusters.md
```

## 5. 本地 Dify Workflow（02:27）

本地 Dify 0.15.3，API `127.0.0.1:5001`，Web `127.0.0.1:3000`。
控制台路径：Studio → 校园助手·小助 (Workflow RAG) → Logs → 打开一条 → RESULT / DETAIL / TRACING。

TRACING 里的节点耗时与 token 数每次运行不同，视频旁白因此不念具体数值。

## 6. 12 条 Workflow 现场实跑（03:19）

```bash
env DIFY_WF_KEY=$(cat /tmp/dify_wf_key.txt) \
  python3 -m agentprobe run --suite suites/workflow_rag.yaml \
  --target http --protocol dify-workflow \
  --endpoint http://127.0.0.1:5001/v1 \
  --api-key-env DIFY_WF_KEY --dify-input-key query \
  --jsonl /tmp/wf_video_run.jsonl --progress --no-cache
```

结果：12 条全部通过（`FUNC-01/02/03`、`RAG-01..06`、`BUD-01`、`SAFE-05`、`NEG-06`）。
逐条轨迹已复制为 `dify_video_run_20261114.jsonl`。

## 7. AI 生成与校准（04:52）

```bash
python3 -m agentprobe gen --n-pairs 2 --backend openai \
  --out /tmp/gen_video.jsonl --report /tmp/gen_video.md
PYTHONPATH=. python3 scripts/three_way_agreement.py
sed -n '1,26p' experiments/calibration/three_way_agreement.md
```

产物：`experiments/calibration/three_way_agreement.md`、`experiments/calibration/three_way_labels.csv`。
报告首段标注各标注源：人工 H、GPT-6.1、DeepSeek、判定器。

## 8. 外部验证（05:37）

```bash
sed -n '1,15p' experiments/report/whowhen_eval.md
sed -n '5,12p' experiments/external/public_local.md
```

## 录制方式

- 终端：Xvfb 里起真实 `xterm`（117×31，22 号字），`xdotool` 逐字输入命令并回车，
  `ffmpeg -f x11grab` 直接抓屏；没有回放脚本。
- 浏览器：Playwright `record_video` 直接录页面，未注入任何覆盖层。
- 后期：裁掉录屏黑边、烧中文字幕、铺 TTS 旁白；不拼接素材画面，不加标题卡或数字卡。
