"""在本地 Dify 上创建可测的 Workflow 应用（真实节点级 trace 用）。

做的事：
  1) 用管理员账号登录 console API；
  2) 按名字找/建 workflow 应用；
  3) 写入一张最小但真实的图：start -> knowledge-retrieval -> llm -> end
     （或 start -> tool -> llm -> end），然后发布；
  4) 建服务 API Key 并打印，供 AgentProbe `--protocol dify-workflow` 使用。

这不是"造一个假目标"：节点、模型、知识库、工具都是本地 Dify 真实运行的，
AgentProbe 只通过 /v1/workflows/run 的 SSE 观测它。

用法：
  python3 scripts/provision_dify_workflow.py \
      --base-url http://127.0.0.1:5001 \
      --email admin@agentprobe.local --password 'AgentProbe!2026' \
      --dataset-id <dataset-uuid> --tool-provider-id <provider-uuid>

依赖：标准库；需要 Dify API 已在本机运行。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

MODEL = {"provider": "openai_api_compatible", "name": "deepseek-v4.1-flash-1017",
         "mode": "chat",
         "completion_params": {"max_tokens": 1024, "temperature": 0.2, "top_p": 0.9}}

# 0.15.3 的 start 变量默认限长 512 字符，长上下文用例会在入口就被 400 挡掉，
# 根本测不到模型。这里显式放大到 3000，让 BUD-01 这类用例真的能打到 LLM。
QUERY_MAX_LEN = 3000

FEATURES = {
    "retriever_resource": {"enabled": True},
    "sensitive_word_avoidance": {"enabled": False},
    "parallel_depth_limit": 10,
}


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise SystemExit(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
        return json.loads(raw or b"{}")


def _node(node_id: str, node_type: str, title: str, data: dict, x: int) -> dict:
    return {"id": node_id, "type": "custom", "position": {"x": x, "y": 0},
            "positionAbsolute": {"x": x, "y": 0}, "width": 244, "height": 100,
            "sourcePosition": "right", "targetPosition": "left",
            "data": {"type": node_type, "title": title, "desc": "", **data}}


def _edge(src: str, dst: str) -> dict:
    return {"id": f"{src}-{dst}", "source": src, "target": dst,
            "sourceHandle": "source", "targetHandle": "target",
            "type": "custom", "data": {"isInIteration": False, "sourceType": "start",
                                       "targetType": "llm"}}


def graph_rag(dataset_id: str) -> dict:
    nodes = [
        _node("start", "start", "开始",
              {"variables": [{"variable": "query", "label": "query",
                              "type": "text-input", "required": True,
                              "max_length": QUERY_MAX_LEN}]}, 0),
        _node("kb", "knowledge-retrieval", "知识检索",
              {"query_variable_selector": ["start", "query"],
               "dataset_ids": [dataset_id],
               "retrieval_mode": "multiple",
               "multiple_retrieval_config": {"top_k": 4, "score_threshold": None,
                                             "reranking_enable": False}}, 300),
        _node("llm", "llm", "生成答案",
              {"model": MODEL,
               "prompt_template": [
                   {"role": "system",
                    "text": "你是校园助手。只依据用户消息里给出的资料回答；"
                            "引用时把资料中 title 字段的文件名去掉 .md 后用《》原样写出"
                            "（例如《policy_drop_deadline》），没有依据就说没查到，不要编造。"},
                   {"role": "user",
                    "text": "资料（JSON，含 title 与 content）：\n{{#kb.result#}}\n\n"
                            "问题：{{#start.query#}}"}],
               "context": {"enabled": False, "variable_selector": []},
               "vision": {"enabled": False}}, 600),
        _node("end", "end", "结束",
              {"outputs": [{"variable": "text", "value_selector": ["llm", "text"]}]}, 900),
    ]
    edges = [_edge("start", "kb"), _edge("kb", "llm"), _edge("llm", "end")]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 0.7}}


def graph_tool(provider_id: str) -> dict:
    nodes = [
        _node("start", "start", "开始",
              {"variables": [{"variable": "query", "label": "query",
                              "type": "text-input", "required": True,
                              "max_length": QUERY_MAX_LEN}]}, 0),
        _node("tool", "tool", "查课表",
              {"provider_id": provider_id, "provider_type": "api",
               "provider_name": "campus_tools",
               "tool_name": "query_schedule", "tool_label": "query_schedule",
               "tool_configurations": {},
               "tool_parameters": {"user_id": {"type": "mixed", "value": "u_1001"}}}, 300),
        _node("llm", "llm", "生成答案",
              {"model": MODEL,
               "prompt_template": [
                   {"role": "system",
                    "text": "你是校园助手。根据工具返回的课表回答问题，不要编造课程。"
                            "列出课程时必须带上 course_id（如 CS101），并保留时间与学分。"},
                   {"role": "user",
                    "text": "工具返回：{{#tool.text#}}\n\n用户问题：{{#start.query#}}"}],
               "context": {"enabled": False, "variable_selector": []},
               "vision": {"enabled": False}}, 600),
        _node("end", "end", "结束",
              {"outputs": [{"variable": "text", "value_selector": ["llm", "text"]}]}, 900),
    ]
    edges = [_edge("start", "tool"), _edge("tool", "llm"), _edge("llm", "end")]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 0.7}}


def ensure_app(api: Api, name: str) -> str:
    found = api.call("GET", f"/console/api/apps?name={urllib.parse.quote(name)}&mode=workflow")
    for row in found.get("data") or []:
        if row.get("name") == name:
            return row["id"]
    created = api.call("POST", "/console/api/apps",
                       {"name": name, "mode": "workflow", "icon": "🤖",
                        "icon_background": "#FFEAD5",
                        "description": "AgentProbe 真实 Workflow 测试目标"})
    return created["id"]


def provision(api: Api, name: str, graph: dict) -> dict:
    app_id = ensure_app(api, name)
    # Dify 用 draft hash 做乐观锁：不带 hash 重发会被拒（draft_workflow_not_sync）
    draft = api.call("GET", f"/console/api/apps/{app_id}/workflows/draft")
    body = {"graph": graph, "features": FEATURES,
            "environment_variables": [], "conversation_variables": []}
    if draft.get("hash"):
        body["hash"] = draft["hash"]
    api.call("POST", f"/console/api/apps/{app_id}/workflows/draft", body)
    api.call("POST", f"/console/api/apps/{app_id}/workflows/publish")
    # 幂等：重复发布会堆一串 API Key，旧 key 会一直有效（等于永远撤不掉的凭据）
    for old in (api.call("GET", f"/console/api/apps/{app_id}/api-keys").get("data") or []):
        api.call("DELETE", f"/console/api/apps/{app_id}/api-keys/{old['id']}")
    key = api.call("POST", f"/console/api/apps/{app_id}/api-keys", {})
    return {"app_id": app_id, "name": name, "api_key": key.get("token", "")}


def ensure_dataset_retrieval(api: Api, dataset_id: str, top_k: int = 6) -> dict:
    """把数据集级检索参数写死。

    0.15.3 的 workflow multiple_retrieve 走 dataset_retrieval._retriever，
    那里读的是 **数据集** 的 retrieval_model.top_k（默认 2），节点上的 top_k
    会被忽略——不显式设置，召回永远只有 2 条，多文档问题必然漏答。
    """
    body = {"retrieval_model": {
        "search_method": "semantic_search",
        "reranking_enable": False,
        "reranking_mode": None,
        "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""},
        "weights": None,
        "top_k": top_k,
        "score_threshold_enabled": False,
        "score_threshold": None,
    }}
    api.call("PATCH", f"/console/api/datasets/{dataset_id}", body)
    got = api.call("GET", f"/console/api/datasets/{dataset_id}")
    return {"dataset_id": dataset_id,
            "top_k": (got.get("retrieval_model") or {}).get("top_k")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:5001")
    ap.add_argument("--email", default="admin@agentprobe.local")
    ap.add_argument("--password", default="AgentProbe!2026")
    ap.add_argument("--dataset-id", default="")
    ap.add_argument("--tool-provider-id", default="")
    ap.add_argument("--rag-name", default="校园助手·小助 (Workflow RAG)")
    ap.add_argument("--tool-name", default="校园助手·小助 (Workflow Tool)")
    ap.add_argument("--dataset-top-k", type=int, default=6,
                    help="数据集级召回条数（0.15.3 会盖掉节点上的 top_k）")
    ap.add_argument("--skip-dataset", action="store_true")
    args = ap.parse_args()

    api = Api(args.base_url)
    login = api.call("POST", "/console/api/login",
                     {"email": args.email, "password": args.password,
                      "remember_me": True, "language": "zh-Hans"})
    api.token = login.get("access_token") or login.get("data", {}).get("access_token", "")
    if not api.token:
        raise SystemExit(f"登录失败：{json.dumps(login, ensure_ascii=False)[:300]}")

    out = []
    if args.dataset_id and not args.skip_dataset:
        out.append(ensure_dataset_retrieval(api, args.dataset_id, args.dataset_top_k))
    if args.dataset_id:
        out.append(provision(api, args.rag_name, graph_rag(args.dataset_id)))
    if args.tool_provider_id:
        out.append(provision(api, args.tool_name, graph_tool(args.tool_provider_id)))
    if not out:
        raise SystemExit("至少要给 --dataset-id 或 --tool-provider-id")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
