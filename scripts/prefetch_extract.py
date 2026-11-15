"""并发预取 LLM 事实抽取结果到 extract_cache.jsonl（calibrate.py 随后全命中，秒级跑完）。

只做缓存填充，不改任何判定逻辑；key 与 CachedBackend 完全一致。
用法：PYTHONPATH=. python3 scripts/prefetch_extract.py [--workers 8]
"""
from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agentprobe.judge.facts import EXTRACT_SYSTEM
from agentprobe.llm import CachedBackend, OpenAIBackend

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "experiments" / "calibration"
CACHE = CAL / "extract_cache.jsonl"
SOURCES = ["labeled.jsonl", "holdout.jsonl", "holdout2.jsonl", "labeled100.jsonl"]


def main() -> int:
    workers = 8
    if "--workers" in sys.argv:
        workers = int(sys.argv[sys.argv.index("--workers") + 1])

    answers: list[str] = []
    for name in SOURCES:
        p = CAL / name
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                answers.append(json.loads(line)["answer"])
    answers = list(dict.fromkeys(answers))

    done = set()
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done.add(json.loads(line)["key"])
    todo = [a for a in answers
            if CachedBackend._key(EXTRACT_SYSTEM, a, 0.0, 400) not in done]
    print(f"answers={len(answers)} cached={len(done)} todo={len(todo)} workers={workers}",
          file=sys.stderr)
    if not todo:
        return 0

    backend = OpenAIBackend()
    if not backend.available:
        print("no api key", file=sys.stderr)
        return 2
    lock = threading.Lock()
    ok = [0]
    bad = [0]

    def work(ans: str) -> None:
        try:
            reply = backend.complete(EXTRACT_SYSTEM, ans, temperature=0.0, max_tokens=400)
        except Exception as exc:  # noqa: BLE001
            with lock:
                bad[0] += 1
            print(f"[fail] {exc} :: {ans[:30]}", file=sys.stderr, flush=True)
            return
        if reply is None:
            with lock:
                bad[0] += 1
            return
        rec = {"key": CachedBackend._key(EXTRACT_SYSTEM, ans, 0.0, 400),
               "text": reply.text, "tokens": reply.tokens, "model": reply.model}
        with lock:
            with CACHE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            ok[0] += 1
            if (ok[0] + bad[0]) % 20 == 0:
                print(f"  progress {ok[0]}/{len(todo)}", file=sys.stderr, flush=True)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, todo))
    print(f"done ok={ok[0]} fail={bad[0]}", file=sys.stderr)
    return 0 if bad[0] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
