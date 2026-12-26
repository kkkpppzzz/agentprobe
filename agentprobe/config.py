"""YAML 目标配置：把「连哪个应用」从命令行参数里挪出来。

示例（configs/dify.yaml）：
    base_url: http://127.0.0.1/v1
    defaults: {timeout: 120, min_interval: 1.0}
    apps:
      chat:     {target: dify,          api_key: "${DIFY_CHAT_API_KEY}"}
      workflow: {target: dify-workflow, api_key: "${DIFY_WORKFLOW_API_KEY}",
                 input_key: query, history_key: history}

密钥永远从环境变量读，配置文件里只放占位符；`${VAR:-default}` 支持默认值。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

# 配置键 -> build_agent 关键字
_KEY_MAP = {
    "target": "target",
    "mode": "target",
    "protocol": "protocol",
    "model": "model",
    "api_key": "api_key",
    "system": "system",
    "timeout": "timeout",
    "min_interval": "min_interval",
    "reset_url": "reset_url",
    "input_key": "dify_input_key",
    "history_key": "dify_history_key",
    "user_input": "dify_user_input",
    "retries": "retries",
    "variant": "variant",
}


def expand_env(value):
    """递归展开 ${VAR} / ${VAR:-default}；未设置的变量留空而不是报错。"""
    if isinstance(value, str):
        def sub(m):
            name, default = m.group(1), m.group(2)
            return os.environ.get(name, default if default is not None else "")
        return ENV_RE.sub(sub, value)
    if isinstance(value, dict):
        return {k: expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_env(v) for v in value]
    return value


def load_config(path: str | Path) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"配置文件顶层必须是映射：{path}")
    return expand_env(data)


def resolve_app(config: dict, app: str | None = None) -> tuple[str, dict]:
    """把配置里的某个 app 解析成 (target, kwargs)。"""
    apps = config.get("apps") or {}
    if app:
        if app not in apps:
            raise SystemExit(f"配置里没有 app「{app}」（可选：{', '.join(apps) or '无'}）")
        entry = apps[app] or {}
    elif len(apps) == 1:
        app, entry = next(iter(apps.items()))
        entry = entry or {}
    elif apps:
        raise SystemExit(f"配置里有多个 app，请用 --app 指定：{', '.join(apps)}")
    else:
        entry = {}

    defaults = config.get("defaults") or {}
    base_url = entry.get("base_url") or config.get("base_url") or ""
    target = str(entry.get("target") or defaults.get("target")
                 or config.get("target") or "dify")
    kw: dict = {"target": target, "endpoint": base_url}
    merged = {**(config.get("defaults") or {}), **entry}
    for key, value in merged.items():
        name = _KEY_MAP.get(key)
        if name and name not in ("target",):
            kw[name] = value
    if "protocol" not in kw:
        kw["protocol"] = {"dify": "dify", "dify-chat": "dify",
                          "dify-workflow": "dify-workflow"}.get(target, "openai")
    kw["app"] = app
    # 指纹字段：app 名 / app_id / 温度 / DSL 路径。只用于证据可追溯，不参与调用。
    fp = {k: merged.get(k) for k in ("app_id", "temperature", "dsl", "version")
          if merged.get(k) not in (None, "")}
    fp["app"] = app
    kw["fingerprint"] = fp
    return target, kw


def effective_target(config_path: str = "", app: str | None = None,
                     target: str = "", protocol: str = "openai",
                     api_key: str = "", values: dict | None = None) -> tuple[str, dict]:
    """配置文件 + 命令行显式值的统一合并入口（CLI 与脚本共用）。"""
    clean = {k: v for k, v in (values or {}).items() if v not in ("", 0, 0.0, None)}
    # `--model default` 是「命令行没指定」的哨兵，不能覆盖配置文件里的真实模型。
    if clean.get("model") == "default":
        clean.pop("model")
    if not config_path:
        kw = {"target": target or "local", "protocol": protocol, **clean}
    else:
        conf_target, conf_kw = resolve_app(load_config(config_path), app or None)
        kw = {"target": conf_target,
              **{k: v for k, v in conf_kw.items() if k != "target"}}
        if target:
            kw["target"] = target
        if protocol != "openai":
            kw["protocol"] = protocol
        kw.update(clean)
    if api_key:
        kw["api_key"] = api_key
    return kw["target"], kw
