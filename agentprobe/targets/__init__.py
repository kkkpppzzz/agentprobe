"""被测目标适配：把「任意外部智能体」接到同一套判定与报告上。"""
from .http import HttpAgent, build_agent

__all__ = ["HttpAgent", "build_agent"]
