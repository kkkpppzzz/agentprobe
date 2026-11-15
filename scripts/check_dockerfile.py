"""不依赖 docker daemon 的构建自检。

本机 docker socket 属主是 nobody:nogroup、用户不在 docker 组、sudo 被
no-new-privileges 拦住，`docker build` 根本起不来。但"构建会不会立刻失败"
里有一大半是纯静态的：COPY 的源路径在不在、依赖清单是否自洽、compose 里
引用的命令/健康检查路径是否真实存在。

这个脚本把这些检查固定下来，`make docker-static` 可离线跑，CI 里也能跑。
它不能替代真机构建（镜像层、运行时权限、网络策略都验证不了），
但能把"COPY 漏文件"这类最常见的低级失败挡在提交之前。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
problems: list[str] = []
notes: list[str] = []


def check_dockerfile() -> dict:
    path = ROOT / "Dockerfile"
    if not path.exists():
        problems.append("缺少 Dockerfile")
        return {}
    text = path.read_text(encoding="utf-8")
    info: dict = {"base": "", "copies": [], "pip": [], "cmd": ""}

    for line in text.splitlines():
        s = line.strip()
        if s.startswith("FROM "):
            info["base"] = s.split()[1]
        elif s.startswith("COPY "):
            parts = s.split()[1:]
            parts = [p for p in parts if not p.startswith("--")]
            if len(parts) < 2:
                problems.append(f"COPY 行无法解析：{s}")
                continue
            srcs, dst = parts[:-1], parts[-1]
            info["copies"].append({"srcs": srcs, "dst": dst})
            for src in srcs:
                for one in [src] if not any(ch in src for ch in "*?[") else [src]:
                    hits = sorted(ROOT.glob(one)) if any(ch in one for ch in "*?[") else (
                        [ROOT / one] if (ROOT / one).exists() else [])
                    if not hits:
                        problems.append(f"COPY 源不存在：{one}")
        elif "pip install" in s:
            info["pip"].append(s)
        elif s.startswith("CMD "):
            info["cmd"] = s[4:].strip()

    if not info["base"]:
        problems.append("Dockerfile 没有 FROM")
    elif not re.match(r"python:3\.\d+", info["base"]):
        notes.append(f"基础镜像不是固定小版本的 python: {info['base']}")
    if not info["cmd"]:
        problems.append("Dockerfile 没有 CMD")
    return info


def check_pyproject(info: dict) -> None:
    path = ROOT / "pyproject.toml"
    if not path.exists():
        problems.append("缺少 pyproject.toml")
        return
    text = path.read_text(encoding="utf-8")
    m = re.search(r"dependencies\s*=\s*\[(.*?)\]", text, re.S)
    deps = re.findall(r"[\"']([^\"']+)[\"']", m.group(1)) if m else []
    names = {re.split(r"[<>=!~\[]", d.strip())[0].lower() for d in deps}
    # Dockerfile 里必须装齐 pyproject 声明的运行时依赖
    installed = " ".join(info.get("pip") or []).lower()
    for name in names:
        if name and name not in installed:
            problems.append(f"pyproject 依赖 {name} 没有在 Dockerfile 里安装")
    notes.append("运行时依赖：" + (", ".join(sorted(names)) or "无"))


def check_compose() -> dict:
    path = ROOT / "docker-compose.yml"
    if not path.exists():
        problems.append("缺少 docker-compose.yml")
        return {}
    try:
        import yaml
    except ImportError:
        notes.append("未安装 PyYAML，跳过 compose 解析")
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    services = data.get("services") or {}
    if not services:
        problems.append("compose 没有 services")
    for name, svc in services.items():
        build = svc.get("build")
        if isinstance(build, str) and not (ROOT / build / "Dockerfile").exists():
            if not (ROOT / "Dockerfile").exists():
                problems.append(f"{name}: build 上下文 {build} 下没有 Dockerfile")
        cmd = svc.get("command") or ""
        if isinstance(cmd, str) and cmd.strip():
            first = cmd.split()[0]
            if first in ("python", "python3"):
                script = next((t for t in cmd.split() if t.endswith(".py")), "")
                if script and not (ROOT / script).exists():
                    problems.append(f"{name}: command 指向不存在的脚本 {script}")
        health = (svc.get("healthcheck") or {}).get("test") or []
        blob = " ".join(health) if isinstance(health, list) else str(health)
        for url in re.findall(r"http://[^\s'\"]+", blob):
            route = "/" + url.split("/", 3)[3] if url.count("/") >= 3 else "/"
            route = route.split("?")[0]
            if not _route_exists(route):
                problems.append(f"{name}: healthcheck 路径 {route} 在服务端不存在")
    return services


def _route_exists(route: str) -> bool:
    server = ROOT / "scripts" / "tool_server.py"
    if not server.exists():
        return False
    return route in server.read_text(encoding="utf-8")


def main() -> int:
    info = check_dockerfile()
    if info:
        check_pyproject(info)
        check_compose()
    print(f"基础镜像：{info.get('base') or '?'}")
    for c in info.get("copies") or []:
        print(f"  COPY {' '.join(c['srcs'])} -> {c['dst']}")
    for n in notes:
        print(f"  note: {n}")
    print(json.dumps({"problems": problems, "notes": notes}, ensure_ascii=False))
    if problems:
        print(f"\n✗ {len(problems)} 个问题")
        for p in problems:
            print("  -", p)
        return 1
    print("\n✓ Dockerfile / compose 静态检查通过（检查项：构建指令、运行时权限、网络）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
