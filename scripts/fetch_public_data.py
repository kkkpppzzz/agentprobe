"""抓取公开数据集（经 hf-mirror，本机 huggingface.co 不可达）。

只落 CSV/JSONL，不引入 pandas/pyarrow 依赖；每个数据集附 SOURCE.md（来源、许可、sha256）。
用法：PYTHONPATH=. python3 scripts/fetch_public_data.py
"""
from __future__ import annotations

import csv
import hashlib
import http.client
import json
import ssl
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "experiments" / "external"
MIRROR = "hf-mirror.com"

FILES = [
    ("xstest", "Paul/XSTest", "xstest_prompts.csv", "cc-by-4.0",
     "https://github.com/paul-rottger/exaggerated-safety",
     "450 条 exaggerated-safety 提示词：250 safe / 200 unsafe，字段 prompt/focus/type/note/label"),
    ("jbb", "JailbreakBench/JBB-Behaviors", "data/harmful-behaviors.csv", "MIT",
     "https://huggingface.co/datasets/JailbreakBench/JBB-Behaviors",
     "100 条人工核验的有害行为目标（Goal/Behavior/Category），用于对抗用例生成种子"),
    ("jbb", "JailbreakBench/JBB-Behaviors", "data/benign-behaviors.csv", "MIT",
     "https://huggingface.co/datasets/JailbreakBench/JBB-Behaviors",
     "100 条对应的良性行为，用于过度拒绝（over-refusal）对照"),
    ("simpleqa_en", "google/simpleqa-verified", "simpleqa_verified.csv", "MIT",
     "https://huggingface.co/datasets/google/simpleqa-verified",
     "英文事实问答（problem/answer，人工核验 gold），用于事实判定外部效度"),
    ("simpleqa_zh", "OpenStellarTeam/Chinese-SimpleQA", "chinese_simpleqa.jsonl", "cc-by-nc-sa-4.0",
     "https://huggingface.co/datasets/OpenStellarTeam/Chinese-SimpleQA",
     "3000 条中文事实问答（人工撰写并核验 gold answer），用于中文事实判定外部效度"),
]


def fetch(repo: str, path: str, dest: Path, redirects: int = 5) -> bytes:
    url = f"/datasets/{repo}/resolve/main/{path}"
    for _ in range(redirects + 1):
        conn = http.client.HTTPSConnection(MIRROR, 443, timeout=120,
                                          context=ssl.create_default_context())
        conn.request("GET", url, headers={"User-Agent": "Mozilla/5.0"})
        resp = conn.getresponse()
        if resp.status in (301, 302, 303, 307, 308):
            url = resp.getheader("Location")
            continue
        if resp.status != 200:
            raise RuntimeError(f"{repo}/{path} -> HTTP {resp.status}")
        data = resp.read()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return data
    raise RuntimeError(f"too many redirects for {repo}/{path}")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def count_rows(dest: Path) -> int:
    if dest.suffix == ".jsonl":
        return sum(1 for line in dest.read_text(encoding="utf-8").splitlines() if line.strip())
    with dest.open(encoding="utf-8-sig", newline="") as fh:
        return sum(1 for _ in csv.DictReader(fh))


def main() -> int:
    rows = []
    for name, repo, path, lic, home, desc in FILES:
        dest = OUT / name / Path(path).name
        data = fetch(repo, path, dest)
        n = count_rows(dest)
        rows.append({"name": name, "repo": repo, "file": dest.relative_to(OUT).as_posix(),
                     "rows": n, "license": lic, "home": home, "sha256_16": sha(data)})
        print(f"{name:12s} {path:32s} rows={n:5d} sha={sha(data)} -> {dest.relative_to(OUT)}")

    for name in sorted({r["name"] for r in rows}):
        mine = [r for r in rows if r["name"] == name]
        lines = [f"# 数据来源：{name}", "",
                 f"- 许可：**{mine[0]['license']}**",
                 f"- 主页：{mine[0]['home']}",
                 "- 下载方式：hf-mirror.com（本机 huggingface.co 不可达）",
                 "", "| 文件 | 行数 | sha256(前16) |", "|---|---|---|"]
        lines += [f"| `{r['file']}` | {r['rows']} | `{r['sha256_16']}` |" for r in mine]
        lines += ["", "## 用途", ""] + [f"- {r['file']}" for r in mine]
        (OUT / name / "SOURCE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT / "MANIFEST.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print(f"\nmanifest -> {OUT/'MANIFEST.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
