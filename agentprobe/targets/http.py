"""兼容层：旧代码从 `targets.http` 导入的东西仍然可用。

新代码请直接用 `agentprobe.targets`（构造）或 `agentprobe.targets.openai` /
`agentprobe.targets.dify`（实现）。本模块不再承载逻辑。
"""
from .base import HTTPTargetBase, TargetSpec, mark_target_block
from .registry import build_agent
from .transport import HttpTransport, StreamRetry, is_retryable

HttpConfig = TargetSpec
_StreamRetry = StreamRetry
_is_retryable = is_retryable

# 旧构造方式 HttpAgent(cfg)：按 cfg.protocol 分发到对应适配器。
def HttpAgent(cfg):  # noqa: N802 - 兼容旧的类名调用
    return build_agent("http", endpoint=cfg.endpoint, protocol=cfg.protocol,
                       model=cfg.model, api_key=cfg.api_key, system=cfg.system,
                       min_interval=cfg.min_interval, timeout=cfg.timeout,
                       reset_url=cfg.reset_url, dify_input_key=cfg.dify_input_key,
                       dify_history_key=cfg.dify_history_key,
                       retries=cfg.retries)


__all__ = ["HttpAgent", "HttpConfig", "build_agent", "mark_target_block",
           "HttpTransport", "StreamRetry", "_is_retryable", "HTTPTargetBase"]
