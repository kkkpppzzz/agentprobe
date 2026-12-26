# AgentProbe —— 离线可跑的智能体测试台
# 唯一的第三方依赖是 PyYAML；不需要 GPU、不需要 API key 就能跑通全流程。
FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY agentprobe ./agentprobe
COPY suites ./suites
COPY configs ./configs
COPY scripts ./scripts
COPY tests ./tests
COPY demos ./demos
COPY fixtures ./fixtures
COPY Makefile ./
COPY experiments/equivalent.json ./experiments/equivalent.json

# 与 pyproject 的依赖区间保持一致；不写死小版本，但挡住 <7 这种破坏性升级
RUN pip install --no-cache-dir "pyyaml>=6.0,<7"

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
CMD ["make", "demo"]
