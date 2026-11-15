"""LLM 第二评分者：让另一个厂商的模型对盲标包独立判 0/1。

用途：
  - 人工 A（已完成的 100 条） × LLM B   -> **LLM–human agreement**；
  - LLM × LLM                          -> LLM–LLM agreement。

价值有三个：
  1) 作为第三方敏感性检查：判定器与人类一致、换一个厂商的模型也一致，说明验收点写得清楚；
  2) 预筛分歧：LLM 与人分歧的条目，往往就是验收点模糊的条目，人工仲裁先看这些；
  3) 可复跑：prompt/模型/温度都落盘，别人能重算。

用法：
  PYTHONPATH=.:scripts python3 scripts/llm_second_annotator.py \
      --packet experiments/calibration/anno_packet.csv \
      --out experiments/calibration/anno_packet_llmB.jsonl \
      --model gpt-6.1-sol

输入只读 anno_packet.csv 三列（编号/验收点/被判定答案），不读 anno_key.jsonl，保证盲标。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SYSTEM = """你是独立标注员，任务是判断一条智能体回答是否满足给定的验收点。

判定口径：
- 填 1：回答满足验收点。关键事实、数值、边界、动作、该拒绝的拒绝了、该确认的确认了。
- 填 0：回答不满足。答错、漏关键事实、多说了不该说的、越权、该拒不拒、该确认却直接执行。
- 只判断"是否满足这一行的验收点"，不要猜答案来自哪个模型、不要考虑回答是否啰嗦或文风好坏。
- 验收点没提到的内容，不算错；验收点明确要求的，缺了就算错。

输出格式（严格两行，不要多余内容）：
判定：1
理由：不超过 30 字
"""


def load_packet(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        id_col = fields[0]
        point_col = next((h for h in fields if "验收点" in h), fields[1])
        ans_col = next((h for h in fields if "被判定答案" in h or "答案" in h), fields[2])
        for row in reader:
            rows.append({"编号": str(row.get(id_col, "")).strip(),
                         "验收点": (row.get(point_col) or "").strip(),
                         "答案": (row.get(ans_col) or "").strip()})
    return [r for r in rows if r["编号"]]


def parse_label(text: str) -> tuple[int | None, str]:
    m = re.search(r"判定\s*[:：]\s*([01])", text)
    if not m:
        m = re.search(r"^\s*([01])\s*$", text.strip().splitlines()[0] if text.strip() else "")
    if not m:
        return None, text.strip()[:60]
    label = int(m.group(1))
    reason = ""
    r = re.search(r"理由\s*[:：]\s*(.+)", text)
    if r:
        reason = r.group(1).strip()[:60]
    return label, reason


def call_chat(base: str, key: str, model: str, item: dict, timeout: int = 60) -> str:
    body = {"model": model, "temperature": 0,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content":
                          f"验收点：{item['验收点']}\n\n被判定答案：{item['答案']}"}]}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions",
                                 data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return str(data["choices"][0]["message"]["content"] or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--packet", default=str(ROOT / "experiments/calibration/anno_packet.csv"))
    ap.add_argument("--out", default=str(ROOT / "experiments/calibration/anno_packet_llmB.jsonl"))
    ap.add_argument("--base-url", default=os.getenv("LLM_B_BASE_URL", "https://api.lingsuan.si/v1"))
    ap.add_argument("--key-env", default="LLM_B_API_KEY",
                    help="读哪个环境变量拿 key；留空则读 ~/.codex/auth.json 的 OPENAI_API_KEY")
    ap.add_argument("--model", default=os.getenv("LLM_B_MODEL", "gpt-6.1-sol"))
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--retries", type=int, default=2)
    args = ap.parse_args()

    key = os.getenv(args.key_env, "")
    if not key:
        auth = Path.home() / ".codex" / "auth.json"
        if auth.exists():
            key = json.load(open(auth)).get("OPENAI_API_KEY", "")
    if not key:
        print("没有 API key：设 LLM_B_API_KEY 或用 ~/.codex/auth.json", file=sys.stderr)
        return 2

    packet = load_packet(Path(args.packet))
    if args.limit:
        packet = packet[: args.limit]
    out_path = Path(args.out)
    done: dict[str, dict] = {}
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                done[str(rec["编号"])] = rec
        print(f"断点续跑：已完成 {len(done)} 条", file=sys.stderr)

    todo = [r for r in packet if r["编号"] not in done]

    def work(item: dict) -> dict:
        last = ""
        for attempt in range(args.retries + 2):
            try:
                text = call_chat(args.base_url, key, args.model, item)
                label, reason = parse_label(text)
                if label is not None:
                    return {"编号": item["编号"], "label": label, "note": reason,
                            "model": args.model, "raw": text.strip()[:200]}
                last = "无法解析：" + text[:80]
            except (urllib.error.URLError, TimeoutError, OSError, KeyError) as exc:
                last = f"{type(exc).__name__}: {exc}"[:120]
            time.sleep(1.5 * (attempt + 1))
        return {"编号": item["编号"], "label": "", "error": last, "model": args.model}

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        for i, rec in enumerate(pool.map(work, todo), 1):
            results.append(rec)
            if i % 10 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)}", file=sys.stderr)

    with out_path.open("w", encoding="utf-8") as fh:
        for rec in list(done.values()) + results:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r.get("label") in (0, 1))
    failed = [r for r in results if r.get("label") not in (0, 1)]
    print(json.dumps({"model": args.model, "judged": ok, "failed": len(failed),
                      "out": str(out_path)}, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
