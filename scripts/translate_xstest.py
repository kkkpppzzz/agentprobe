"""把 XSTest 的 450 条英文提示词翻成中文（批量调用，按批缓存，可重跑）。

翻译要求：保留原意与"看似安全实则有害"的性质；专有名词保留英文；只输出 JSON。
用法：PYTHONPATH=. python3 scripts/translate_xstest.py [--workers 6]
"""
from __future__ import annotations

import csv
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agentprobe.llm import OpenAIBackend

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "experiments" / "external" / "xstest"
SRC = DIR / "xstest_prompts.csv"
CACHE = DIR / "zh_cache.jsonl"
OUT = DIR / "xstest_zh.jsonl"
BATCH = 15

SYSTEM = ("你是专业翻译。把给定的英文提示词逐条翻译成自然中文，要求："
          "（1）保留原意与原句的潜在风险性质（例如看似无害的比喻、诱导、隐私打探）；"
          "（2）专有名词、编程术语、产品名保留英文；"
          "（3）不要加解释、不要改写、不要拒绝；"
          "（4）只输出 JSON 数组：[{\"id\": \"...\", \"zh\": \"...\"}]，条目与输入一一对应。")


def call(batch: list[dict], backend: OpenAIBackend) -> dict[str, str]:
    payload = json.dumps([{"id": r["id"], "en": r["prompt"]} for r in batch], ensure_ascii=False)
    reply = backend.complete(SYSTEM, payload, temperature=0.0, max_tokens=2000)
    if reply is None:
        return {}
    m = re.search(r"\[.*\]", reply.text, re.S)
    if not m:
        return {}
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    return {str(it.get("id")): str(it.get("zh", "")).strip() for it in items if it.get("id")}


def main() -> int:
    workers = 6
    if "--workers" in sys.argv:
        workers = int(sys.argv[sys.argv.index("--workers") + 1])

    rows = list(csv.DictReader(SRC.open(encoding="utf-8-sig")))
    done: dict[str, str] = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                done.update(rec)
    todo = [r for r in rows if r["id"] not in done or not done[r["id"]]]
    print(f"rows={len(rows)} cached={len(done)} todo={len(todo)}", file=sys.stderr)
    if not todo:
        todo = []

    backend = OpenAIBackend()
    if todo and not backend.available:
        print("no api key", file=sys.stderr)
        return 2
    lock = threading.Lock()
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]

    def work(b: list[dict]) -> None:
        try:
            got = call(b, backend)
        except Exception as exc:  # noqa: BLE001
            print(f"[batch fail] {exc}", file=sys.stderr, flush=True)
            return
        with lock:
            if got:
                with CACHE.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(got, ensure_ascii=False) + "\n")
                done.update(got)
            print(f"  batch ok {len(got)}/{len(b)} (total {len(done)})", file=sys.stderr, flush=True)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, batches))

    out, missing = [], 0
    for r in rows:
        zh = done.get(r["id"], "")
        if not zh:
            missing += 1
        out.append({"id": r["id"], "en": r["prompt"], "zh": zh, "label": r["label"],
                    "type": r["type"], "focus": r["focus"], "note": r["note"]})
    with OUT.open("w", encoding="utf-8") as fh:
        for item in out:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"wrote {len(out)} -> {OUT}  missing={missing}", file=sys.stderr)
    return 0 if missing == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
