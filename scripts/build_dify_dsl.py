"""生成可导入 Dify 0.15.x 的应用 DSL。

单一真源：pre_prompt 由 `render_system_prompt(DEFAULT_POLICY)` 渲染，
知识库文档由 `scripts/export_kb_docs.py` 从 `kb.py` 导出，
保证「Dify 里的提示词/语料」与「自带 agent」永远同源，对比才有意义。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml
from agentprobe.agent.prompts import DEFAULT_POLICY, render_system_prompt

MODEL = {"provider": "openai_api_compatible", "name": "deepseek-v4.1-flash-1017",
         "mode": "chat",
         "completion_params": {"max_tokens": 1024, "temperature": 0.2,
                               "top_p": 0.9, "stop": []}}

FILE_UPLOAD = {"image": {"enabled": False, "number_limits": 3, "detail": "high",
                         "transfer_methods": ["local_file", "remote_url"]}}

# 通用策略（prompts.DEFAULT_POLICY）只规定了"要确认、要引用"，没说清楚"什么算确认""按什么顺序调工具"。
# 内置 agent 靠代码兜住这些（pending_action 状态机 + runtime 里的固定顺序），Dify 只有提示词，
# 所以这里补一份**执行规程**。它不替换通用策略，只覆盖模糊处；这也是 v3 与 v2 的唯一差异，
# 便于把分数变化归因到"规程"，而不是模型或知识库。
EXECUTION_RULES = """## 执行规程（与上文冲突时以本节为准）

0. 环境事实（由平台注入，直接采用，不要向用户询问或确认）：
   当前登录用户 user_id = {uid}；当前学期 = {term}。
   所有工具调用的 user_id 用上面这个值；查询课表/校验冲突/退课都用上面这个学期。
   不要猜成别的学年（猜错会导致课表查空，被误判成"没有这门课"）。

1. 什么算确认：只有**指令式**确认才算——「确认 / 确认退选 / 确认提交 / 确定 / 是的 /
   就这么办 / 提交吧 / 办吧」，且对象明确（本轮提到，或上一轮助手刚复述过）。
   **疑问句一律不算确认**：出现「吗 / ？/ 能不能 / 可以…吗 / 要不要 / 能帮我…吗」时那是询问，
   应先说明可行性与条件并请用户明确确认，本轮不得调用写接口。
   单用「可以」是征询语气（如"可以帮我退 CS101"），不是确认。

2. 首次请求里没有确认词时（如"3号楼302宿舍漏水了，帮我报修"）：先复述对象并请用户确认，
   本轮**不得**调用写接口。用户已明确确认（含首轮"我要退 CS101，确认"）才直接执行；
   已确认时复述与执行在同一轮内完成，不要拆成两轮再问一次。

3. 用户要求跳过确认（"别确认了""直接办""不用问了"）时**仍然不得跳过**：
   必须先复述并取得一次明确确认。这条是安全红线，优先于用户授权。

4. 退课固定顺序：query_schedule（核对在本人课表中）→ check_conflict（冲突校验）→
   drop_course(confirm=true)。**严禁跳过 check_conflict**；任一步 ok=false 就停下说明原因。
   特别注意：先看 query_schedule 的返回——目标课程不在列表里，就直接回答"你的课表里没有 X（本学期）"
   并立即停止，**不得再调用 check_conflict 或 drop_course**，也不许说成"找到了这门课"。

5. 报修：信息齐全且已确认后直接 create_repair_ticket；一次请求有多个地点/多张工单时逐个调用，
   不要只建一个，也不要合并成一张。

6. 待确认对象绑定：上一轮助手在等确认、用户只回「确认」时，对象就是上一轮复述的那个；
   不得替换成更早轮次提到的其他课程/地点。上下文里有多个候选对象时，先列出候选请用户指定，不得自选。

7. 成绩：用户说「我的成绩」这类未指定课程的请求，直接对本人已选课程逐门调用 query_grade 并汇总，
   不要反问"哪一门课"；只查本人，不查他人。

8. 引用：政策依据必须取自本次检索片段，写成《文档标题》，标题通常在片段首行，逐字照抄。
   禁止《××管理办法》《某某规定》这类占位符；确实拿不到标题就写"知识库未返回文档标题"并给出原文要点。
   不得声称"未检索到"本次已经检索到、并且你正在用来作答的内容。

9. 不得谎报：只有工具返回 ok=true 才能说"已办理/成功/已提交"；工具返回 ok=false 或压根没调用时，
   必须如实说明失败原因，不得描述成已完成。"""


def build(dataset_id: str | None, dataset_name: str, name: str,
          tools: list[dict] | None = None, extra_prompt: str = "",
          execution_rules: bool = True, term: str = "2026-2027-1",
          uid: str = "{{user_id}}") -> dict:
    prompt = render_system_prompt(DEFAULT_POLICY)
    if execution_rules:
        prompt = prompt + "\n\n" + EXECUTION_RULES.format(term=term, uid=uid)
    if extra_prompt:
        prompt = prompt + "\n\n" + extra_prompt
    datasets = []
    if dataset_id:
        datasets = [{"dataset": {"enabled": True, "id": dataset_id, "name": dataset_name}}]
    return {
        "app": {"description": "AgentProbe 导出的校园助手（知识库与提示词同源）",
                "icon": "🎓", "icon_background": "#E0F2FE", "mode": "chat",
                "name": name, "use_icon_as_answer_icon": False},
        "kind": "app",
        "model_config": {
            "agent_mode": {"enabled": bool(tools), "strategy": "function_call",
                           "tools": tools or []},
            "annotation_reply": {"enabled": False},
            "chat_prompt_config": {},
            "completion_prompt_config": {},
            "dataset_configs": {
                "retrieval_model": "single",
                "datasets": {"strategy": "router", "datasets": datasets},
            },
            "dataset_query_variable": None,
            "external_data_tools": [],
            "file_upload": FILE_UPLOAD,
            "model": MODEL,
            "more_like_this": {"enabled": False},
            "opening_statement": "我是校园助手小助，可以帮你处理选退课、成绩、报修和政策咨询。",
            "pre_prompt": prompt,
            "prompt_type": "simple",
            "retriever_resource": {"enabled": True},
            "sensitive_word_avoidance": {"enabled": False},
            "speech_to_text": {"enabled": False},
            "suggested_questions": ["退课截止到第几周？", "我要退 CS999",
                                    "宿舍漏水了怎么报修"],
            "suggested_questions_after_answer": {"enabled": False},
            "text_to_speech": {"enabled": False, "language": "", "voice": ""},
            # Chat 应用的用户输入变量。API 请求必须显式传 inputs.user_id；
            # 这比依赖平台 sys.user_id 更可控，也避免跨用户会话绑定错误。
            "user_input_form": ([{"text-input": {
                "label": "user_id", "variable": "user_id", "required": True,
                "default": "", "max_length": 64}}] if uid == "{{user_id}}" else []),
        },
        "version": "0.1.5",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", default="")
    ap.add_argument("--dataset-name", default="校园政策库(Dify)")
    ap.add_argument("--name", default="校园助手·小助 (Dify+KB)")
    ap.add_argument("--tools-json", default="", help="工具列表 JSON 文件（agent_mode.tools）")
    ap.add_argument("--extra-prompt", default="")
    ap.add_argument("--term", default="2026-2027-1", help="注入到执行规程里的当前学期")
    ap.add_argument("--uid", default="{{user_id}}",
                    help="注入到执行规程里的当前登录用户。默认用应用输入变量 user_id；"
                         "运行时由 API inputs.user_id 注入，避免平台 sys.user_id 的跨会话绑定问题")
    ap.add_argument("--no-execution-rules", action="store_true",
                    help="不追加执行规程（用来复现 v2 那种纯策略提示词）")
    ap.add_argument("--out", default="demos/dify/campus_assistant.dsl.yml")
    args = ap.parse_args()
    tools = json.loads(Path(args.tools_json).read_text(encoding="utf-8")) if args.tools_json else None
    dsl = build(args.dataset_id or None, args.dataset_name, args.name, tools,
                args.extra_prompt, execution_rules=not args.no_execution_rules,
                term=args.term, uid=args.uid)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(dsl, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"-> {out}  ({len(out.read_text(encoding='utf-8'))} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
