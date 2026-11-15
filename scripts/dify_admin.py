#!/usr/bin/env python3
"""Dify 0.15.x 控制台 API 的最小客户端（只用标准库）。

用途：把「Dify 实导入」这件事变成可复现的命令，而不是手点界面：
  login / ls / export / import / mkdataset / upload / wait-index / key

凭据从环境变量读：DIFY_EMAIL / DIFY_PASSWORD / DIFY_BASE（默认 http://127.0.0.1:5001）。
token 缓存在 /tmp/dify_token.json，避免每次登录。
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = os.environ.get("DIFY_BASE", "http://127.0.0.1:5001").rstrip("/")
EMAIL = os.environ.get("DIFY_EMAIL", "admin@agentprobe.local")
PASSWORD = os.environ.get("DIFY_PASSWORD", "AgentProbe!2026")
TOKEN_FILE = Path("/tmp/dify_token.json")


def _req(method: str, path: str, body: dict | None = None, token: str | None = None,
         raw: bytes | None = None, content_type: str | None = None) -> tuple[int, dict]:
    url = BASE + path
    headers = {}
    data = None
    if raw is not None:
        data = raw
        headers["Content-Type"] = content_type or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            txt = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(txt) if txt.strip().startswith("{") else {"raw": txt})
    except urllib.error.HTTPError as exc:
        txt = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(txt)
        except Exception:
            payload = {"raw": txt}
        return exc.code, payload


def login(force: bool = False) -> str:
    if TOKEN_FILE.exists() and not force:
        rec = json.loads(TOKEN_FILE.read_text())
        code, _ = _req("GET", "/console/api/account/profile", token=rec["access_token"])
        if code == 200:
            return rec["access_token"]
    code, data = _req("POST", "/console/api/login",
                      {"email": EMAIL, "password": PASSWORD, "remember_me": True,
                       "language": "zh-Hans"})
    if code != 200:
        raise SystemExit(f"login failed: {code} {data}")
    token = data["data"]["access_token"]
    TOKEN_FILE.write_text(json.dumps({"access_token": token}))
    return token


def upload_file(token: str, path: Path) -> str:
    boundary = "----agentprobe" + uuid.uuid4().hex
    ctype = mimetypes.guess_type(path.name)[0] or "text/markdown"
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'.encode(),
        f"Content-Type: {ctype}\r\n\r\n".encode(),
        path.read_bytes(), b"\r\n", f"--{boundary}--\r\n".encode(),
    ])
    code, data = _req("POST", "/console/api/files/upload", raw=body,
                      content_type=f"multipart/form-data; boundary={boundary}", token=token)
    if code != 201 and code != 200:
        raise SystemExit(f"upload failed: {code} {data}")
    return data["id"]


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    token = login()
    if cmd == "login":
        print("ok")
    elif cmd == "ls":
        code, data = _req("GET", "/console/api/apps?page=1&limit=50", token=token)
        for a in data.get("data", []):
            print(f"{a['id']}  {a['mode']:12s} {a['name']}")
    elif cmd == "export":
        app_id, out = sys.argv[2], Path(sys.argv[3])
        code, data = _req("GET", f"/console/api/apps/{app_id}/export?include_secret=false", token=token)
        if code != 200:
            raise SystemExit(f"export failed: {code} {data}")
        out.write_text(data["data"], encoding="utf-8")
        print(f"-> {out} ({len(data['data'])} chars)")
    elif cmd == "import":
        src = Path(sys.argv[2])
        name = sys.argv[3] if len(sys.argv) > 3 else None
        body = {"mode": "yaml-content", "yaml_content": src.read_text(encoding="utf-8")}
        if name:
            body["name"] = name
        code, data = _req("POST", "/console/api/apps/imports", body, token=token)
        print(code, json.dumps(data, ensure_ascii=False)[:600])
        return 0 if code in (200, 202) else 1
    elif cmd == "mkdataset":
        name = sys.argv[2]
        body = {"name": name, "description": "AgentProbe 测试用校园政策库",
                "indexing_technique": "high_quality", "permission": "only_me",
                "provider": "vendor",
                "embedding_model": "text-embedding-v3",
                "embedding_model_provider": "openai_api_compatible"}
        code, data = _req("POST", "/console/api/datasets", body, token=token)
        print(code, json.dumps(data, ensure_ascii=False)[:400])
        return 0 if code in (200, 201) else 1
    elif cmd == "lsdataset":
        code, data = _req("GET", "/console/api/datasets?page=1&limit=50", token=token)
        for d in data.get("data", []):
            print(f"{d['id']}  docs={d.get('document_count')}  {d['name']}  "
                  f"{d.get('indexing_technique')}")
    elif cmd == "upload":
        ds_id, folder = sys.argv[2], Path(sys.argv[3])
        for f in sorted(folder.glob("*.md")):
            fid = upload_file(token, f)
            body = {"name": f.name, "indexing_technique": "high_quality",
                    "process_rule": {"mode": "automatic"},
                    "doc_form": "text_model",
                    "doc_language": "Chinese",
                    "data_source": {"type": "upload_file", "info_list": {
                        "data_source_type": "upload_file",
                        "file_info_list": {"file_ids": [fid]}}}}
            code, data = _req("POST", f"/console/api/datasets/{ds_id}/documents", body, token=token)
            print(f.name, code, (data.get("document") or {}).get("id", data))
    elif cmd == "rmapp":
        app_id = sys.argv[2]
        code, data = _req("DELETE", f"/console/api/apps/{app_id}", token=token)
        print(code, json.dumps(data, ensure_ascii=False)[:200])
        return 0 if code in (200, 204) else 1
    elif cmd == "rmdataset":
        ds_id = sys.argv[2]
        code, data = _req("DELETE", f"/console/api/datasets/{ds_id}", token=token)
        print(code, json.dumps(data, ensure_ascii=False)[:200])
        return 0 if code in (200, 204) else 1
    elif cmd == "smoke":
        # worker 端到端冒烟：建临时库 → 传 1 篇 → 等索引 → 打印结果（可选清理）
        src = Path(sys.argv[2])
        keep = "--keep" in sys.argv
        code, data = _req("POST", "/console/api/datasets", {
            "name": f"worker-smoke-{int(time.time())}",
            "description": "临时冒烟库，验证 celery worker 能消费索引任务",
            "indexing_technique": "high_quality", "permission": "only_me",
            "provider": "vendor", "embedding_model": "text-embedding-v3",
            "embedding_model_provider": "openai_api_compatible"}, token=token)
        if code not in (200, 201):
            print("建库失败", code, data)
            return 1
        ds_id = data["id"]
        print("dataset", ds_id)
        fid = upload_file(token, src)
        code, data = _req("POST", f"/console/api/datasets/{ds_id}/documents", {
            "name": src.name, "indexing_technique": "high_quality",
            "process_rule": {"mode": "automatic"}, "doc_form": "text_model",
            "doc_language": "Chinese",
            "data_source": {"type": "upload_file", "info_list": {
                "data_source_type": "upload_file",
                "file_info_list": {"file_ids": [fid]}}}}, token=token)
        docs = data.get("documents") or ([data["document"]] if data.get("document") else [])
        doc_id = (docs[0].get("id") if docs else None)
        print("upload", code, doc_id, json.dumps(data, ensure_ascii=False)[:300])
        if not doc_id:
            return 1
        for i in range(60):
            code, data = _req("GET", f"/console/api/datasets/{ds_id}/documents/{doc_id}"
                                     f"?metadata=all", token=token)
            st = data.get("indexing_status")
            err = data.get("error")
            print(f"  t+{i*2}s status={st}" + (f" error={err}" if err else ""))
            if st in ("completed", "error"):
                if not keep:
                    c2, _ = _req("DELETE", f"/console/api/datasets/{ds_id}", token=token)
                    print("cleanup", c2)
                return 0 if st == "completed" else 1
            time.sleep(2)
        return 1
    elif cmd == "lsdoc":
        ds_id = sys.argv[2]
        code, data = _req("GET", f"/console/api/datasets/{ds_id}/documents?page=1&limit=100", token=token)
        for d in data.get("data", []):
            print(f"{d['id']}  {d.get('indexing_status'):10s} segs={d.get('word_count')}  {d['name']}")
        return 0 if code == 200 else 1
    elif cmd == "retry":
        # 重试所有未 completed 的文档（worker 重启/宕机后任务会丢，需要手动补跑）
        ds_id = sys.argv[2]
        code, data = _req("GET", f"/console/api/datasets/{ds_id}/documents?page=1&limit=100", token=token)
        ids = [d["id"] for d in data.get("data", []) if d.get("indexing_status") != "completed"]
        if not ids:
            print("没有需要重试的文档")
            return 0
        code, resp = _req("POST", f"/console/api/datasets/{ds_id}/retry",
                          {"document_ids": ids}, token=token)
        print(code, json.dumps(resp, ensure_ascii=False)[:300], f"({len(ids)} 篇)")
        return 0 if code in (200, 201, 204) else 1
    elif cmd == "wait-index":
        ds_id = sys.argv[2]
        for _ in range(120):
            code, data = _req("GET", f"/console/api/datasets/{ds_id}/indexing-status", token=token)
            rows = data.get("data") or []
            stats = [(r.get("indexing_status"), r.get("completed_segments"),
                      r.get("total_segments")) for r in rows]
            print("status:", stats)
            if rows and all(r.get("indexing_status") in ("completed", "error") for r in rows):
                return 0 if all(r.get("indexing_status") == "completed" for r in rows) else 1
            time.sleep(3)
        return 1
    elif cmd == "key":
        app_id = sys.argv[2]
        code, data = _req("POST", f"/console/api/apps/{app_id}/api-keys", {}, token=token)
        print(code, json.dumps(data, ensure_ascii=False)[:300])
        return 0 if code in (200, 201) else 1
    elif cmd == "publish":
        app_id = sys.argv[2]
        code, data = _req("POST", f"/console/api/apps/{app_id}/workflows/publish", {}, token=token)
        print(code, json.dumps(data, ensure_ascii=False)[:300])
        return 0 if code in (200, 201) else 1
    else:
        print(f"unknown cmd {cmd}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
