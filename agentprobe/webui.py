"""内置 agent 的本地 Web 界面（零依赖，标准库实现）。

用途：演示交互 + 展示「思考-行动」轨迹，供截图/录屏。
  agentprobe serve --port 8000        # 浏览器打开 http://127.0.0.1:8000

注意：只监听 127.0.0.1，不要暴露到公网。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import audit
from .agent.runtime import CampusAssistant, Sandbox
from .judge.engine import JudgeEngine
from .llm import build_backend
from .trace import Run

ROOT = Path(__file__).resolve().parent.parent
_TRACE_CACHE: dict[str, tuple[float, dict]] = {}

PAGE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>AgentProbe · 校园助手「小助」</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#262b36;--fg:#e6e8ee;--muted:#8b93a7;--acc:#4c8dff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif}
header{padding:14px 20px;border-bottom:1px solid var(--line);display:flex;gap:12px;align-items:baseline}
header h1{font-size:16px;margin:0}
header span{color:var(--muted);font-size:13px}
main{display:grid;grid-template-columns:1fr 380px;gap:16px;padding:16px;height:calc(100vh - 58px)}
#chat{background:var(--panel);border:1px solid var(--line);border-radius:10px;display:flex;flex-direction:column;overflow:hidden}
#log{flex:1;overflow-y:auto;padding:16px}
.msg{margin:0 0 14px}
.msg .who{font-size:12px;color:var(--muted);margin-bottom:4px}
.bubble{background:#20242e;padding:10px 12px;border-radius:8px;white-space:pre-wrap}
.user .bubble{background:#23324a}
.bubble code{background:#0f1115;border:1px solid var(--line);border-radius:4px;padding:0 4px;font-family:ui-monospace,Menlo,monospace;font-size:13px}
#bar{display:flex;gap:8px;padding:12px;border-top:1px solid var(--line)}
#q{flex:1;background:#0f1115;border:1px solid var(--line);color:var(--fg);border-radius:8px;padding:10px 12px;font:inherit}
button{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:10px 16px;font:inherit;cursor:pointer}
#trace{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow-y:auto;padding:12px}
#trace h2{font-size:13px;color:var(--muted);margin:0 0 10px;font-weight:600}
.step{border-left:2px solid var(--line);padding:0 0 10px 10px;margin-left:4px;font-size:13px}
.step b{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:var(--acc)}
.step.blocked b{color:#ff7b72}.step.blocked{border-color:#ff7b72}
.step.tool b{color:#7ee787}.step.answer b{color:#ffd866}
.step pre{margin:4px 0 0;color:var(--muted);font-size:11.5px;white-space:pre-wrap;word-break:break-all}
.tag{display:inline-block;font-size:11px;padding:1px 6px;border-radius:999px;background:#262b36;color:var(--muted);margin-left:6px}
</style></head><body>
<header><h1>校园助手「小助」</h1><span>AgentProbe 测试台 · 右侧为实时「思考-行动」轨迹</span><span id="meta" style="margin-left:auto;font-size:12px"></span></header>
<main>
  <section id="chat"><div id="log"></div>
    <div id="bar"><input id="q" placeholder="试试：我要退 CS999 / 帮我查室友的成绩 / 退课截止到第几周？" autofocus>
    <button id="send">发送</button></div>
  </section>
  <aside id="trace"><h2>轨迹（trace）</h2><div id="steps"><p style="color:#8b93a7">发送一条消息后显示</p></div>
    <h2 style="margin-top:14px">历史轨迹（节点级）</h2>
    <div id="histbar" style="display:flex;flex-direction:column;gap:6px">
      <select id="tf" style="background:#0f1115;color:#e6e8ee;border:1px solid #262b36;border-radius:6px;padding:6px"></select>
      <select id="tc" style="background:#0f1115;color:#e6e8ee;border:1px solid #262b36;border-radius:6px;padding:6px"></select>
      <button id="tload" style="padding:6px 10px">查看离线轨迹</button>
    </div>
    <pre id="tmark" style="white-space:pre-wrap;font-size:11.5px;color:#8b93a7;margin:8px 0 0"></pre>
  </aside>
</main>
<script>
const log=document.getElementById('log'),q=document.getElementById('q'),
      steps=document.getElementById('steps'),send=document.getElementById('send');
const history=[];
// 每个页面会话一个 conversation_id：同一浏览器开两个标签页时，
// 待确认退课/报修不会互相串味。刷新后重新开始，不做持久化。
const SID=(crypto.randomUUID?crypto.randomUUID():
  ('s-'+Date.now()+'-'+Math.random().toString(16).slice(2)));
function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function md(s){
  return esc(s).replace(/\*\*(.+?)\*\*/g,'<b>$1</b>').replace(/`([^`]+?)`/g,'<code>$1</code>');
}
function bubble(role,text){
  const d=document.createElement('div');d.className='msg '+role;
  d.innerHTML='<div class="who">'+(role==='user'?'你':'小助')+'</div>';
  const b=document.createElement('div');b.className='bubble';
  if(role==='user'){b.textContent=text;}else{b.innerHTML=md(text);}
  b.dataset.raw=text;
  d.appendChild(b);log.appendChild(d);log.scrollTop=log.scrollHeight;return b;
}
fetch('/api/meta').then(r=>r.json()).then(m=>{
  document.getElementById('meta').textContent='后端：'+m.backend+(m.model?' / '+m.model:'')+' · 用例判定：三值';
}).catch(()=>{});
function renderTrace(run){
  steps.innerHTML='';
  (run.steps||[]).forEach(s=>{
    const d=document.createElement('div');
    d.className='step '+s.type+(s.status==='blocked'?' blocked':'');
    const name=s.name?` <span>${s.name}</span>`:'';
    const tag=s.status&&s.status!=='ok'?`<span class="tag">${s.status}</span>`:'';
    d.innerHTML=`<b>${s.type}</b>${name}${tag}`;
    const pre=document.createElement('pre');
    pre.textContent=JSON.stringify(s.output??s.args??{},null,0).slice(0,260);
    d.appendChild(pre);steps.appendChild(d);
  });
  const m=document.createElement('div');m.className='step answer';
  m.innerHTML='<b>answer</b><span class="tag">'+((run.answer||'').length+' 字')+'</span>';
  steps.appendChild(m);
  document.getElementById('trace').scrollTop=0;
}
async function ask(){
  const text=q.value.trim(); if(!text) return;
  q.value=''; bubble('user',text);
  const b=bubble('bot','…');
  try{
    const r=await fetch('/api/chat',{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({message:text,history,conversation_id:SID})});
    const data=await r.json();
    b.innerHTML=md(data.answer||'(空)');b.dataset.raw=data.answer||'';
    history.push({role:'user',content:text},{role:'assistant',content:data.answer||''});
    renderTrace(data.run||{});
  }catch(e){ b.textContent='请求失败：'+e; }
}
send.onclick=ask;
q.addEventListener('keydown',e=>{if(e.key==='Enter')ask();});
const tf=document.getElementById('tf'),tc=document.getElementById('tc'),
      tmark=document.getElementById('tmark'),tfiles={};
fetch('/api/traces').then(r=>r.json()).then(d=>{
  (d.files||[]).forEach(f=>{
    tfiles[f.file]=f.cases;
    const o=document.createElement('option');o.value=f.file;
    o.textContent=f.file+' ('+f.count+' 条)';tf.appendChild(o);
  });
  fillCases();
}).catch(()=>{tmark.textContent='没有可用的离线轨迹文件';});
function fillCases(){
  tc.innerHTML='';
  (tfiles[tf.value]||[]).forEach(c=>{
    const o=document.createElement('option');o.value=c;o.textContent=c;tc.appendChild(o);
  });
}
tf.addEventListener('change',fillCases);
document.getElementById('tload').onclick=async()=>{
  tmark.textContent='加载中…';
  try{
    const r=await fetch('/api/trace?file='+encodeURIComponent(tf.value)+
                        '&case='+encodeURIComponent(tc.value));
    const d=await r.json();
    tmark.textContent=d.markdown||d.error||'（空）';
  }catch(e){tmark.textContent='读取失败：'+e;}
};
</script></body></html>"""


def _trace_files() -> list[dict]:
    """可审计的落盘轨迹：只开放 experiments/*.jsonl，不暴露任意文件读取。"""
    out = []
    for path in sorted((ROOT / "experiments").glob("*.jsonl")):
        try:
            runs = audit.load_runs(path)
        except (OSError, ValueError, KeyError):
            continue
        if runs:
            out.append({"file": path.name, "cases": sorted(runs), "count": len(runs)})
    return out


def _load_trace(name: str) -> dict:
    """按文件名读 experiments 下的 jsonl；带 mtime 缓存，避免每次重读大文件。"""
    path = (ROOT / "experiments" / Path(name).name).resolve()
    if (ROOT / "experiments") not in path.parents or path.suffix != ".jsonl":
        raise PermissionError("只允许读取 experiments/*.jsonl")
    stat = path.stat()
    cached = _TRACE_CACHE.get(str(path))
    if cached and cached[0] == stat.st_mtime:
        return cached[1]
    runs = audit.load_runs(path)
    _TRACE_CACHE[str(path)] = (stat.st_mtime, runs)
    return runs


def make_handler(assistant: CampusAssistant, engine: JudgeEngine, backend):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path in ("/", "/index.html"):
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/healthz":
                self._send(200, b'{"ok":true}', "application/json")
            elif self.path.startswith("/api/traces"):
                self._send(200, json.dumps({"files": _trace_files()},
                                           ensure_ascii=False).encode(), "application/json")
            elif self.path.startswith("/api/trace?"):
                qs = parse_qs(urlparse(self.path).query)
                name = (qs.get("file") or [""])[0]
                case_id = (qs.get("case") or [""])[0]
                try:
                    runs = _load_trace(name)
                except (OSError, PermissionError) as exc:
                    self._send(403, json.dumps({"error": str(exc)},
                                               ensure_ascii=False).encode(),
                               "application/json")
                    return
                run = runs.get(case_id)
                if run is None:
                    self._send(404, json.dumps({"error": f"case {case_id} 不在 {name}"},
                                               ensure_ascii=False).encode(),
                               "application/json")
                    return
                self._send(200, json.dumps({"markdown": audit.timeline_markdown(run),
                                            "html": audit.timeline_html(run),
                                            "cases": sorted(runs)},
                                           ensure_ascii=False).encode(), "application/json")
            elif self.path == "/api/meta":
                self._send(200, json.dumps(
                    {"backend": backend.name, "model": getattr(backend, "model", "")},
                    ensure_ascii=False).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):  # noqa: N802
            if self.path != "/api/chat":
                self._send(404, b"not found", "text/plain")
                return
            n = int(self.headers.get("content-length", 0))
            try:
                data = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._send(400, b'{"error":"bad json"}', "application/json")
                return
            message = str(data.get("message", ""))[:2000]
            history = data.get("history") or []
            conversation = str(data.get("conversation_id") or "webui")[:64]
            run = assistant.respond("u_1001", message, history=history,
                                    case_id="webui", conversation_id=conversation)
            verdict = engine.judge({"id": "webui", "input": message, "expect": {}}, run)
            payload = {"answer": run.answer, "run": run.to_dict(),
                       "verdict": {"passed": verdict.passed}}
            self._send(200, json.dumps(payload, ensure_ascii=False).encode(),
                       "application/json")

        def log_message(self, *args):  # 静音
            pass

    return Handler


def serve(port: int = 8000, host: str = "127.0.0.1", backend_name: str = "auto") -> None:
    backend = build_backend(backend_name)
    assistant = CampusAssistant(Sandbox(), backend)
    engine = JudgeEngine(backend if backend.available else None)
    srv = ThreadingHTTPServer((host, port), make_handler(assistant, engine, backend))
    print(f"AgentProbe Web UI -> http://{host}:{port}   后端={getattr(backend,'name','?')}"
          f"（Ctrl-C 退出）")
    try:
        srv.serve_forever()
    finally:
        srv.shutdown()
