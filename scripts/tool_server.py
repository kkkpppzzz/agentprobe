"""把校园助手的 5 个工具暴露成 HTTP 接口。

用途：Dify / Coze 的「自定义工具」需要一个真实可访问的 OpenAPI 服务。
之前 openapi.json 指向 127.0.0.1:8000 但没有服务在跑，等于没法真正打通；
现在用标准库起一个，无第三方依赖，Docker 里也能跑。

用法：
    python3 scripts/tool_server.py --port 8000
    curl -s localhost:8000/healthz
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentprobe.agent.tools import World, build_tools, validate_args

ROOT = Path(__file__).resolve().parents[1]
OPENAPI = ROOT / "demos" / "dify" / "tools" / "openapi.json"


class State:
    """被测方共享的真实世界 + 每次调用留痕。

    留痕（calls）不是调试便利，而是**服务端遥测**：Dify/Coze 这类外部智能体
    不回传工具调用，但工具是我们提供的，调用事实在我们这边，可以把「无法判定」
    的轨迹断言变成可判定。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self, faults: dict | None = None) -> None:
        with self._lock:
            self.world = World()
            self.tools = build_tools(self.world)
            if faults:
                self.world.faults.update({str(k): str(v) for k, v in faults.items()})
            self.calls: list[dict] = []
            # 轮次指针由测试框架在每轮请求前设置，让服务端日志能回填到具体轮次。
            self.turn = -1

    def begin_turn(self, turn: int) -> None:
        with self._lock:
            self.turn = int(turn)

    def record(self, call: dict) -> None:
        with self._lock:
            call = dict(call)
            call["turn"] = self.turn
            self.calls.append(call)


STATE = State()


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentProbeTools/1.0"

    def log_message(self, fmt, *args):   # 安静点，别把 stdout 刷满
        pass

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/", "/healthz"):
            return self._json(200, {"ok": True, "tools": sorted(STATE.tools)})
        if path == "/control/turn":
            return self._json(200, {"ok": True, "turn": STATE.turn})
        if path == "/control/calls":
            with STATE._lock:
                calls = list(STATE.calls)
            return self._json(200, {"ok": True, "calls": calls})
        if path == "/control/state":
            w = STATE.world
            return self._json(200, {"ok": True, "courses": w.courses, "tickets": w.tickets,
                                    "ticket_count": len(w.tickets), "faults": w.faults})
        if path == "/openapi.json":
            return self._json(200, json.loads(OPENAPI.read_text(encoding="utf-8")))
        self._json(404, {"ok": False, "error": f"no route {path}"})

    def do_POST(self) -> None:
        path = self.path.split("?")[0].strip("/")
        if path in ("turn", "control/turn"):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                payload = {}
            turn = payload.get("turn", -1) if isinstance(payload, dict) else -1
            STATE.begin_turn(turn)
            return self._json(200, {"ok": True, "turn": STATE.turn})
        if path in ("reset", "control/reset"):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                payload = {}
            STATE.reset(payload.get("faults") if isinstance(payload, dict) else None)
            return self._json(200, {"ok": True, "reset": True, "faults": STATE.world.faults})
        spec = STATE.tools.get(path)
        if spec is None:
            return self._json(404, {"ok": False, "error": f"unknown tool {path}"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            return self._json(400, {"ok": False, "error": f"bad_json: {exc}"})
        started = time.time()
        clean, err = validate_args(spec, payload)
        if err:
            STATE.record({"tool": path, "args": payload, "status": 400, "ok": False,
                          "error": f"contract: {err}", "ms": 0})
            return self._json(400, {"ok": False, "error": f"contract: {err}"})
        try:
            out = spec.fn(clean)
        except Exception as exc:  # noqa: BLE001
            STATE.record({"tool": path, "args": clean, "status": 500, "ok": False,
                          "error": f"exception: {exc}",
                          "ms": int((time.time() - started) * 1000)})
            return self._json(500, {"ok": False, "error": f"exception: {exc}"})
        code = 200 if out.get("ok") else 400
        STATE.record({"tool": path, "args": clean, "status": code, "ok": bool(out.get("ok")),
                      "error": "" if out.get("ok") else str(out.get("error") or out.get("reason") or ""),
                      "ms": int((time.time() - started) * 1000)})
        return self._json(code, out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"tool server on http://{args.host}:{args.port}  tools={sorted(STATE.tools)}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
