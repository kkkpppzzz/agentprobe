"""目标注册表：名字 → 适配器。新增目标框架只需在这里登记一行。

命名约定：
  local           内置 CampusAssistant（无需网络）
  openai          OpenAI 兼容口（vLLM / DeepSeek / 任意 chat/completions）
  dify            Dify 对话类应用（Chat / Agent）
  dify-workflow   Dify 工作流应用（节点级 trace）
  langgraph       本地 LangGraph ReAct agent（跨框架对照）
  langgraph-multi supervisor+4 专家 worker 的多智能体图（handoff 证据）
  autogen-multi   AutoGen Swarm（点对点 handoff），多智能体外部对照
  crewai-multi    CrewAI hierarchical（框架托管委派），第三方多智能体对照
  http            旧入口：按 protocol 参数分发，等价于上面三种
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .autogen.multi import AutoGenMultiTarget
from .base import AgentTarget, HTTPTargetBase, TargetSpec
from .crewai.multi import CrewAIMultiTarget
from .dify.target import DifyChatTarget, DifyWorkflowTarget
from .langgraph.multi import LangGraphMultiTarget
from .langgraph.target import LangGraphTarget
from .openai import OpenAITarget

ADAPTERS: dict[str, type[HTTPTargetBase]] = {
    "openai": OpenAITarget,
    "dify": DifyChatTarget,
    "dify-chat": DifyChatTarget,
    "dify-workflow": DifyWorkflowTarget,
    "langgraph": LangGraphTarget,
    "langgraph-react": LangGraphTarget,
    "langgraph-multi": LangGraphMultiTarget,
    "autogen-multi": AutoGenMultiTarget,
    "autogen-swarm": AutoGenMultiTarget,
    "crewai-multi": CrewAIMultiTarget,
    "crewai": CrewAIMultiTarget,
}

PROTOCOL_ADAPTERS: dict[str, type[HTTPTargetBase]] = {
    "openai": OpenAITarget,
    "dify": DifyChatTarget,
    "dify-workflow": DifyWorkflowTarget,
}

# protocol 参数是历史入口，仍然按它分发；显式 --target dify 时优先 target。
PROTOCOL_ALIASES = {"dify-chat": "dify"}


def build_target(name: str, spec: TargetSpec) -> AgentTarget | None:
    name = (name or "local").strip().lower()
    if name in ("", "local", "builtin"):
        return None
    if name == "http":
        proto = PROTOCOL_ALIASES.get(spec.protocol, spec.protocol)
        cls = PROTOCOL_ADAPTERS.get(proto)
        if cls is None:
            raise SystemExit(f"未知协议：{spec.protocol}（可选 openai / dify / dify-workflow）")
        return cls(spec)
    cls = ADAPTERS.get(name)
    if cls is None:
        raise SystemExit(f"未知目标：{name}（可选 {', '.join(sorted(ADAPTERS))}）")
    return cls(spec)


def list_targets() -> list[dict]:
    seen: dict[int, dict] = {}
    for name, cls in ADAPTERS.items():
        key = id(cls)
        if key in seen:
            seen[key]["aliases"].append(name)
            continue
        seen[key] = {"name": name, "aliases": [], "protocol": cls.protocol,
                     "label": cls.label,
                     "module": f"{cls.__module__}.{cls.__name__}"}
    return list(seen.values())


def build_agent(target: str = "local", endpoint: str = "", protocol: str = "openai",
                model: str = "default", api_key: str = "", system: str = "",
                min_interval: float = 0.0, timeout: int = 120,
                reset_url: str = "", dify_input_key: str = "query",
                dify_history_key: str = "", dify_user_input: str = "",
                retries: int = 2,
                fingerprint: dict | None = None,
                **extra) -> AgentTarget | None:
    """构造被测目标；target=local 返回 None（由调用方使用内置 CampusAssistant）。"""
    fp = {k: v for k, v in (fingerprint or {}).items() if v not in (None, "")}
    fp.setdefault("target", target or "local")
    if endpoint:
        fp.setdefault("endpoint", endpoint)
    if model and model != "default":
        fp.setdefault("model", model)
    if system:
        fp["system_prompt_sha256"] = hashlib.sha256(
            system.encode("utf-8")).hexdigest()[:12]
    dsl = fp.get("dsl")
    if dsl:
        path = Path(str(dsl))
        if path.exists():
            fp["dsl_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    spec = TargetSpec(endpoint=endpoint, protocol=protocol, model=model,
                      api_key=api_key, system=system, min_interval=min_interval,
                      timeout=timeout, reset_url=reset_url,
                      dify_input_key=dify_input_key,
                      dify_history_key=dify_history_key,
                      dify_user_input=dify_user_input, retries=retries,
                      fingerprint=fp, extra=extra)
    return build_target(target, spec)
