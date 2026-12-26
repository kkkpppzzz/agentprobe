"""第三方框架接入层：不把 LangChain 变成运行时硬依赖。"""
from .langchain import AgentProbeCallbackHandler

__all__ = ["AgentProbeCallbackHandler"]
