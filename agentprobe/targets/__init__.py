"""被测目标适配层。

分层：transport（收发）→ telemetry（工具证据）→ base（调用骨架）
→ <protocol>（请求/响应翻译）→ registry（命名与构造）。

Dify 是首选目标：`dify`（对话应用）与 `dify-workflow`（工作流应用，
节点级 trace）都是一等公民。
"""
from .base import AgentTarget, HTTPTargetBase, TargetSpec, mark_target_block
from .registry import ADAPTERS, build_agent, build_target, list_targets

__all__ = ["AgentTarget", "HTTPTargetBase", "TargetSpec", "mark_target_block",
           "ADAPTERS", "build_agent", "build_target", "list_targets"]
