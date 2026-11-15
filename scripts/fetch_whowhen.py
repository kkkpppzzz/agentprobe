"""抓取 Who&When（公开智能体失败归因数据集）到 experiments/external/whowhen。

HuggingFace 主站被 gated，这里走 hf-mirror.com；只下载 parquet 与 README，
并写 SOURCE.md（来源、许可、sha256），保证外部验证可复现。

用法：python3 scripts/fetch_whowhen.py
"""
from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "experiments" / "external" / "whowhen"
MIRROR = "hf-mirror.com"
REPO = "Kevin355/Who_and_When"
FILES = ("Hand-Crafted.parquet", "Algorithm-Generated.parquet")
LICENSE = "见上游仓库；数据集卡未声明 SPDX，引用 Zhang et al. 2025 (arXiv:2505.00212)"
HOME = "https://huggingface.co/datasets/Kevin355/Who_and_When"


def fetch(path: str) -> bytes:
    url = f"https://{MIRROR}/datasets/{REPO}/resolve/main/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    if resp.status != 200 or not data:
        raise RuntimeError(f"{path} -> HTTP {resp.status}, {len(data)} bytes")
    return data


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in FILES:
        data = fetch(name)
        if len(data) < 100_000:
            raise RuntimeError(f"{name} 只有 {len(data)} 字节，拒绝写入（可能是镜像异常）")
        dest = OUT / name
        dest.write_bytes(data)
        rows.append((name, len(data), hashlib.sha256(data).hexdigest()[:16]))
        print(f"{name:32s} {len(data):>9,d} bytes  sha256={rows[-1][2]}")
    lines = ["# 数据来源：Who&When", "",
             f"- 仓库：{HOME}",
             f"- 镜像：https://{MIRROR}/datasets/{REPO}",
             "- 论文：Zhang et al., 2025, *Which Agent Causes Task Failures and When?* "
             "(arXiv:2505.00212)",
             f"- 许可：{LICENSE}",
             "- 内容：184 条人工标注的失败轨迹（58 hand-crafted + 126 algorithm-generated），"
             "每条含责任智能体、决定性错误步（0 基 history 下标）与自然语言原因。",
             "", "| 文件 | 字节 | sha256(16) |", "|---|---:|---|"]
    lines += [f"| {n} | {s:,} | `{h}` |" for n, s, h in rows]
    (OUT / "SOURCE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT / "MANIFEST.json").write_text(json.dumps(
        {"repo": REPO, "files": [{"name": n, "bytes": s, "sha256_16": h} for n, s, h in rows]},
        indent=1), encoding="utf-8")
    print(f"-> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
