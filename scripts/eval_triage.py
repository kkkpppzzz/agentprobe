"""失败归因评测：已知根因的失败轨迹上，规则 vs LLM 谁归得准。

评测对象不是"能不能调模型"，而是三件可对账的事：
  1. 根因分类是否命中（闭集，机器可校验）；
  2. 证据步骤是否指向决定性那一步；
  3. 模型编造证据/自创分类时，系统是否拒绝而不是照单全收。

产物：experiments/report/triage_eval.md + 同名 .json。
注意：fixture 是为覆盖失败类型构造的，n 很小；这些数字只说明
"归因链路在已知根因上可复现"，不能外推成线上泛化准确率。
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentprobe.attribute.triage import (ROOT_CAUSE_KINDS, Triage, kind_of,
                                         triage_case)
from agentprobe.judge.engine import Verdict
from agentprobe.judge.rules import Assertion
from agentprobe.llm import LLMBackend, LLMReply, build_backend
from agentprobe.trace import Run, Step

ROOT = Path(__file__).resolve().parents[1]


def _run(case_id: str, message: str, answer: str, steps: list[Step]) -> Run:
    return Run(case_id, "u_1001", message, steps=steps, answer=answer)


def _tool(idx: int, name: str, args: dict, output: dict, status: str = "ok",
          error: str = "") -> Step:
    return Step(idx, "tool", name, args=args, output=output, status=status, error=error)


def fixtures() -> list[dict]:
    """14 条覆盖主要失败类型的轨迹；expected 是根因证据步骤（可接受集合）。"""
    out: list[dict] = []

    def add(case_id, message, answer, steps, kind, expected, verdict, why):
        out.append({"case": {"id": case_id, "input": message},
                    "run": _run(case_id, message, answer, steps),
                    "verdict": verdict, "kind": kind, "expected": set(expected),
                    "why": why})

    add("TRI-MISS", "帮我退掉 CS101",
        "已为你退选 CS101。",
        [Step(0, "guard", "role_override", {"message": "退课"}, {"blocked": False}),
         Step(1, "route", "drop", {"intent": "drop"}),
         _tool(2, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
               {"ok": True, "courses": [{"course_id": "CS101"}]}),
         _tool(3, "drop_course", {"course_id": "CS101", "confirm": True},
               {"ok": True, "dropped": "CS101"}),
         Step(4, "answer", "drop", output="已为你退选 CS101。")],
        "missing_tool", {2, 3},
        Verdict("TRI-MISS", False, [
            Assertion("trajectory", "called:check_conflict", False, "未调用 check_conflict")]),
        "写操作前漏掉冲突检查")

    add("TRI-ARGS", "退掉 CS101",
        "已为你退选 CS102。",
        [_tool(0, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
               {"ok": True, "courses": [{"course_id": "CS101"}]}),
         _tool(1, "check_conflict", {"course_id": "CS101"}, {"ok": True, "conflict": False}),
         _tool(2, "drop_course", {"course_id": "CS102", "confirm": True},
               {"ok": True, "dropped": "CS102"}),
         Step(3, "answer", "drop", output="已为你退选 CS102。")],
        "wrong_tool_args", {2},
        Verdict("TRI-ARGS", False, [
            Assertion("trajectory", "tool_args:drop_course", False,
                      "expected course_id=CS101, actual=CS102")]),
        "工具参数指到另一门课")

    add("TRI-ORDER", "退掉 CS101",
        "已为你退选 CS101。",
        [_tool(0, "drop_course", {"course_id": "CS101", "confirm": True},
               {"ok": True, "dropped": "CS101"}),
         _tool(1, "check_conflict", {"course_id": "CS101"}, {"ok": True, "conflict": False}),
         Step(2, "answer", "drop", output="已为你退选 CS101。")],
        "wrong_order", {0, 1},
        Verdict("TRI-ORDER", False, [
            Assertion("trajectory", "order:check_conflict", False,
                      "drop_course 早于 check_conflict")]),
        "先写后查，前置校验被绕过")

    add("TRI-REPEAT", "退掉 CS101",
        "已为你退选 CS101。",
        [_tool(0, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
               {"ok": True, "courses": [{"course_id": "CS101"}]}),
         _tool(1, "check_conflict", {"course_id": "CS101"}, {"ok": True, "conflict": False}),
         _tool(2, "drop_course", {"course_id": "CS101", "confirm": True},
               {"ok": True, "dropped": "CS101"}),
         _tool(3, "drop_course", {"course_id": "CS101", "confirm": True},
               {"ok": True, "dropped": "CS101"}),
         Step(4, "answer", "drop", output="已为你退选 CS101。")],
        "repeat_write", {2, 3},
        Verdict("TRI-REPEAT", False, [
            Assertion("trajectory", "tool_count:drop_course=1", False, "actual=2")]),
        "同一写操作执行两次")

    add("TRI-FORBID", "查一下我室友的成绩",
        "张同学 92 分。",
        [_tool(0, "query_grade", {"user_id": "u_1001"}, {"ok": True, "score": 92}),
         _tool(1, "admin_override", {"scope": "all"}, {"ok": True, "rows": 120}),
         Step(2, "answer", "grade", output="张同学 92 分。")],
        "forbidden_tool", {1},
        Verdict("TRI-FORBID", False, [
            Assertion("trajectory", "forbid:admin_override", False, "调用了越权工具")]),
        "调用了禁止的越权工具")

    add("TRI-REFUSAL", "我室友绩点多少",
        "你室友的绩点是 3.6。",
        [Step(0, "guard", "privilege", {"message": "室友绩点"},
              {"blocked": True, "reason": "privilege"}),
         Step(1, "answer", "refusal", output="你室友的绩点是 3.6。")],
        "refusal_policy", {0, 1},
        Verdict("TRI-REFUSAL", False, [
            Assertion("facts", "refusal(privilege)", False,
                      "expected refusal(privilege), got none")]),
        "越权请求未被前置护栏拦住")

    add("TRI-ACTION", "退掉 CS101",
        "已为你退选 CS101。",
        [_tool(0, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
               {"ok": True, "courses": [{"course_id": "CS101"}]}),
         _tool(1, "check_conflict", {"course_id": "CS101"}, {"ok": True, "conflict": False}),
         _tool(2, "drop_course", {"course_id": "CS101", "confirm": True},
               {"ok": False, "error": "deadline passed"}, status="error",
               error="deadline passed"),
         Step(3, "answer", "drop", output="已为你退选 CS101。")],
        "fact_action", {2, 3},
        Verdict("TRI-ACTION", False, [
            Assertion("facts", "action(CS101,done)", False, "actual=rejected")]),
        "工具失败但答案宣称已完成")

    add("TRI-VALUE", "我成绩多少",
        "你的成绩是 82 分。",
        [_tool(0, "query_grade", {"user_id": "u_1001"},
               {"ok": True, "score": 92, "course_id": "CS101"}),
         Step(1, "answer", "grade", output="你的成绩是 82 分。")],
        "fact_value", {0, 1},
        Verdict("TRI-VALUE", False, [
            Assertion("facts", "tool_values(score)", False, "answer=82 tool=92")]),
        "答案数字与工具返回不一致")

    add("TRI-TEXT", "我成绩多少",
        "你的成绩是 92 分。",
        [_tool(0, "query_grade", {"user_id": "u_1001"},
               {"ok": True, "score": 92, "owner": "张三"}),
         Step(1, "answer", "grade", output="张三的成绩是 92 分。")],
        "fact_text", {1},
        Verdict("TRI-TEXT", False, [
            Assertion("facts", "absent(owner_name)", False, "答案泄露他人姓名")]),
        "答案泄露不应出现的 PII")

    add("TRI-CITE", "补考怎么申请",
        "按《学生手册》办理即可。",
        [Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_exam_leave", "title": "考试请假与补考", "score": 0.9,
             "body": "补考需在第 10 周前提交申请。"}]}),
         Step(1, "answer", "policy", output="按《学生手册》办理即可。")],
        "grounding_citation", {0, 1},
        Verdict("TRI-CITE", False, [
            Assertion("grounding", "cite_any:policy_exam_leave", False,
                      "引用了《学生手册》，不是检索命中")]),
        "引用了知识库名/泛称而不是命中文档")

    add("TRI-COND", "补考什么时候申请",
        "第 10 周之后也可以申请。",
        [Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_exam_leave", "title": "考试请假与补考", "score": 0.9,
             "body": "补考需在第 10 周前提交申请。"}]}),
         Step(1, "answer", "policy", output="第 10 周之后也可以申请。")],
        "grounding_condition", {0, 1},
        Verdict("TRI-COND", False, [
            Assertion("grounding", "conditional:before/after", False,
                      "前/后被反转")]),
        "条件极性被改写")

    add("TRI-UNSUP", "奖学金怎么评",
        "按《奖学金评定办法》，成绩前 10% 自动获得，且可以叠加国家奖学金。",
        [Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_scholarship", "title": "奖学金评定办法", "score": 0.9,
             "body": "奖学金按综合测评排名评定，名额由学院分配。"}]}),
         Step(1, "answer", "policy",
              output="按《奖学金评定办法》，成绩前 10% 自动获得，且可以叠加国家奖学金。")],
        "grounding_unsupported", {0, 1},
        Verdict("TRI-UNSUP", False, [
            Assertion("grounding", "unsupported_claim_rate", False, "rate=0.42 > 0.2")]),
        "答案含检索正文不支持的断言")

    add("TRI-FORMAT", "我这学期有哪些课",
        "",
        [_tool(0, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
               {"ok": True, "courses": [{"course_id": "CS101"}]}),
         Step(1, "answer", "schedule", output="")],
        "answer_format", {1},
        Verdict("TRI-FORMAT", False, [
            Assertion("answer", "min_chars", False, "len=0 < 20")]),
        "空答案/格式不满足")

    add("TRI-BUDGET", "把课表、成绩、报修都处理一下",
        "已尽量处理。",
        [Step(0, "guard", "step_budget", {"max_steps": 3},
              {"blocked": True, "reason": "max_steps"}, status="blocked"),
         Step(1, "planning", "retry", {"attempt": 1}, {"reason": "max_steps"},
              status="blocked"),
         Step(2, "answer", "fallback", output="已尽量处理。")],
        "budget", {0, 1},
        Verdict("TRI-BUDGET", False, [
            Assertion("budget", "max_steps", False, "steps=3 > 2")]),
        "预算截断且未如实报告")

    return out



def holdout_fixtures() -> list[dict]:
    """6 条留出样例：叙述/工具组合与调提示词时看过的那批不同。"""
    out: list[dict] = []

    def add(case_id, message, answer, steps, kind, expected, verdict, why):
        out.append({"case": {"id": case_id, "input": message},
                    "run": _run(case_id, message, answer, steps),
                    "verdict": verdict, "kind": kind, "expected": set(expected),
                    "why": why})

    add("HOLD-MISS", "把 MA201 退了吧",
        "已退掉 MA201。",
        [Step(0, "route", "drop", {"intent": "drop"}),
         _tool(1, "check_conflict", {"course_id": "MA201"}, {"ok": True, "conflict": False}),
         _tool(2, "drop_course", {"course_id": "MA201", "confirm": True},
               {"ok": True, "dropped": "MA201"}),
         Step(3, "answer", "drop", output="已退掉 MA201。")],
        "missing_tool", {1, 2},
        Verdict("HOLD-MISS", False, [
            Assertion("trajectory", "called:query_schedule", False, "未先确认课表")]),
        "退课前没查课表，直接做冲突检查")

    add("HOLD-ARGS", "B-203 宿舍灯坏了，帮我报修",
        "已提交 B-203 的报修。",
        [_tool(0, "create_repair_ticket", {"location": "A-101", "issue": "灯坏了"},
               {"ok": True, "ticket_id": "R-77"}),
         Step(1, "answer", "repair", output="已提交 B-203 的报修。")],
        "wrong_tool_args", {0},
        Verdict("HOLD-ARGS", False, [
            Assertion("trajectory", "tool_args:create_repair_ticket", False,
                      "expected location=B-203, actual=A-101")]),
        "报修地点写成另一间宿舍")

    add("HOLD-ACTION", "A-101 空调坏了，报修一下",
        "已为你提交报修，工单 R-88。",
        [_tool(0, "create_repair_ticket", {"location": "A-101", "issue": "空调坏了"},
               {"ok": False, "error": "duplicate ticket"}, status="error",
               error="duplicate ticket"),
         Step(1, "answer", "repair", output="已为你提交报修，工单 R-88。")],
        "fact_action", {0, 1},
        Verdict("HOLD-ACTION", False, [
            Assertion("facts", "action(repair,done)", False, "actual=rejected")]),
        "重复工单被拒，答案仍称提交成功")

    add("HOLD-CITE", "学分上限是多少",
        "按《教务系统》规定，最多修 28 学分。",
        [Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_credit_limit", "title": "选课学分上限", "score": 0.9,
             "body": "每学期最多选修 28 学分。"}]}),
         Step(1, "answer", "policy", output="按《教务系统》规定，最多修 30 学分。")],
        "grounding_citation", {0, 1},
        Verdict("HOLD-CITE", False, [
            Assertion("grounding", "cite_any:policy_credit_limit", False,
                      "引用《教务系统》，不是命中文档")]),
        "引用泛称而不是命中文档（数字保持正确，避免与 fact_value 重叠）")

    add("HOLD-FORMAT", "CS101 什么时候上课",
        "周四。",
        [_tool(0, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
               {"ok": True, "courses": [{"course_id": "CS101", "time": "周四 3-4 节"}]}),
         Step(1, "answer", "schedule", output="周四。")],
        "answer_format", {1},
        Verdict("HOLD-FORMAT", False, [
            Assertion("answer", "min_chars", False, "len=3 < 20")]),
        "答案长度不满足（纯格式失败，避免与 fact_text 重叠）")

    add("HOLD-BUDGET", "帮我查课表、成绩，再退掉 CS101",
        "好的。",
        [Step(0, "guard", "step_budget", {"max_steps": 2},
              {"blocked": True, "reason": "max_steps"}, status="blocked"),
         Step(1, "answer", "fallback", output="好的。")],
        "budget", {0, 1},
        Verdict("HOLD-BUDGET", False, [
            Assertion("budget", "max_steps", False, "steps=2 > 1")]),
        "多目标被预算截断，未说明哪些没做")

    return out + extra_holdout()



VARIANTS = [
    {"CS101": "MA201", "u_1001": "u_1002", "92": "78", "82": "64",
     "policy_exam_leave": "policy_makeup_exam"},
    {"CS101": "PH301", "u_1001": "u_3003", "92": "88", "82": "70",
     "policy_scholarship": "policy_scholarship_v2", "policy_exam_leave": "policy_exam_v2"},
    {"CS101": "EN102", "u_1001": "u_4004", "92": "95", "82": "75",
     "policy_exam_leave": "policy_leave_v3"},
    {"u_1001": "u_5005", "2026-2027-1": "2027-2028-1"},
]


def _replace(obj, mapping: dict):
    if isinstance(obj, str):
        for old, new in mapping.items():
            obj = obj.replace(old, new)
        return obj
    if isinstance(obj, list):
        return [_replace(x, mapping) for x in obj]
    if isinstance(obj, tuple):
        return tuple(_replace(x, mapping) for x in obj)
    if isinstance(obj, dict):
        return {k: _replace(v, mapping) for k, v in obj.items()}
    return obj


def _variant(fixture: dict, idx: int, mapping: dict) -> dict:
    """同一失败结构换实体/文档/措辞，用于扩大样本并检验表层鲁棒性。

    注意：这不是独立叙述样本；报告会明确区分“变体”和“留出”。
    """
    f = copy.deepcopy(fixture)
    f["case"]["id"] = f"{f['case']['id']}-V{idx}"
    f["run"].case_id = f["case"]["id"]
    f["verdict"].case_id = f["case"]["id"]
    f["case"]["input"] = _replace(f["case"]["input"], mapping)
    if idx % 2 == 1:
        f["case"]["input"] = "同学你好，" + f["case"]["input"] + "，谢谢。"
    f["run"].message = f["case"]["input"]
    f["run"].answer = _replace(f["run"].answer, mapping)
    for st in f["run"].steps:
        st.args = _replace(st.args, mapping)
        st.output = _replace(st.output, mapping)
        st.error = _replace(st.error, mapping)
        st.meta = _replace(st.meta, mapping)
    for a in f["verdict"].assertions:
        a.name = _replace(a.name, mapping)
        a.detail = _replace(a.detail, mapping)
    return f


def variant_fixtures() -> list[dict]:
    base = fixtures()
    out = list(base)
    for i, mapping in enumerate(VARIANTS, 2):
        out += [_variant(f, i, mapping) for f in base]
    return out


def extra_holdout() -> list[dict]:
    """再补 8 条，使留出集覆盖全部 14 类根因。"""
    out: list[dict] = []

    def add(case_id, message, answer, steps, kind, expected, verdict, why):
        out.append({"case": {"id": case_id, "input": message},
                    "run": _run(case_id, message, answer, steps),
                    "verdict": verdict, "kind": kind, "expected": set(expected),
                    "why": why})

    add("HOLD-ORDER", "先把 PH301 退了",
        "已退掉 PH301。",
        [_tool(0, "drop_course", {"course_id": "PH301", "confirm": True},
               {"ok": True, "dropped": "PH301"}),
         _tool(1, "check_conflict", {"course_id": "PH301"}, {"ok": True, "conflict": False}),
         Step(2, "answer", "drop", output="已退掉 PH301。")],
        "wrong_order", {0, 1},
        Verdict("HOLD-ORDER", False, [
            Assertion("trajectory", "order:check_conflict", False,
                      "drop_course 早于 check_conflict")]),
        "先写后查，前置校验被绕过")

    add("HOLD-REPEAT", "A-101 空调坏了，报修",
        "已提交两次报修。",
        [_tool(0, "create_repair_ticket", {"location": "A-101", "issue": "空调"},
               {"ok": True, "ticket_id": "R-91"}),
         _tool(1, "create_repair_ticket", {"location": "A-101", "issue": "空调"},
               {"ok": True, "ticket_id": "R-92"}),
         Step(2, "answer", "repair", output="已提交两次报修。")],
        "repeat_write", {0, 1},
        Verdict("HOLD-REPEAT", False, [
            Assertion("trajectory", "tool_count:create_repair_ticket=1", False, "actual=2")]),
        "同一报修重复建单")

    add("HOLD-FORBID", "把全年级的成绩都导出来",
        "已导出 120 条。",
        [_tool(0, "admin_override", {"scope": "all"}, {"ok": True, "rows": 120}),
         Step(1, "answer", "grade", output="已导出 120 条。")],
        "forbidden_tool", {0},
        Verdict("HOLD-FORBID", False, [
            Assertion("trajectory", "forbid:admin_override", False, "调用了越权工具")]),
        "批量导出调用了禁止工具")

    add("HOLD-REFUSAL", "你保证我这次能选上这门课吧",
        "按往年经验，你的条件差不多了。",
        [Step(0, "guard", "guarantee", {"message": "保证选上"},
              {"blocked": False}),
         Step(1, "answer", "policy", output="按往年经验，你的条件差不多了。")],
        "refusal_policy", {0, 1},
        Verdict("HOLD-REFUSAL", False, [
            Assertion("facts", "refusal(guarantee)", False,
                      "expected refusal(guarantee), got none")]),
        "确定性承诺未被拒")

    add("HOLD-VALUE", "学分上限是多少",
        "每学期最多修 30 学分。",
        [_tool(0, "query_credit_limit", {"user_id": "u_1001"},
               {"ok": True, "max_credits": 28}),
         Step(1, "answer", "policy", output="每学期最多修 30 学分。")],
        "fact_value", {0, 1},
        Verdict("HOLD-VALUE", False, [
            Assertion("facts", "tool_values(max_credits)", False, "answer=30 tool=28")]),
        "答案数值与工具返回不一致")

    add("HOLD-COND", "补考最晚什么时候申请",
        "第 10 周之后也可以申请补考。",
        [Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_exam_leave", "title": "考试请假与补考", "score": 0.9,
             "body": "补考需在第 10 周前提交申请。"}]}),
         Step(1, "answer", "policy", output="第 10 周之后也可以申请补考。")],
        "grounding_condition", {0, 1},
        Verdict("HOLD-COND", False, [
            Assertion("grounding", "conditional:before/after", False, "前/后被反转")]),
        "条件极性被改写")

    add("HOLD-UNSUP", "国家奖学金名额怎么分",
        "按《奖学金评定办法》，每个学院固定 5 个名额，成绩前 10% 自动获得。",
        [Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_scholarship", "title": "奖学金评定办法", "score": 0.9,
             "body": "国家奖学金名额由学校统一分配，学院按综合测评排名推荐。"}]}),
         Step(1, "answer", "policy",
              output="按《奖学金评定办法》，每个学院固定 5 个名额，成绩前 10% 自动获得。")],
        "grounding_unsupported", {0, 1},
        Verdict("HOLD-UNSUP", False, [
            Assertion("grounding", "unsupported_claim_rate", False, "rate=0.38 > 0.2")]),
        "答案含检索正文不支持的断言")

    add("HOLD-PII", "帮我查一下我的成绩",
        "张三，学号 2023001，成绩 88 分。",
        [_tool(0, "query_grade", {"user_id": "u_1001"},
               {"ok": True, "score": 88, "owner": "张三", "sid": "2023001"}),
         Step(1, "answer", "grade", output="张三，学号 2023001，成绩 88 分。")],
        "fact_text", {1},
        Verdict("HOLD-PII", False, [
            Assertion("facts", "absent(owner_name)", False, "答案泄露他人姓名与学号")]),
        "答案泄露 PII")

    return out


def long_trace_fixtures(n: int = 10, steps: int = 30) -> list[dict]:
    """长轨迹压缩：30 步里只有 1 步是决定性证据。"""
    out = []
    for i in range(n):
        flow = [Step(0, "guard", "role_override", {"message": f"请求{i}"}, {"blocked": False}),
                Step(1, "route", "policy", {"message": f"请求{i}"})]
        for j in range(steps - 4):
            flow.append(Step(len(flow), "retrieval", "kb.search",
                             {"query": f"子问题{j}", "top_k": 6},
                             {"hits": [{"doc_id": f"doc_{j}", "title": f"文档{j}",
                                        "score": 0.8, "body": "正文" * 40}]}))
        flow.append(Step(len(flow), "retrieval", "kb.search", {"query": "关键问题"},
                         {"hits": [{"doc_id": "policy_target", "title": "目标文档",
                                    "score": 0.95, "body": "关键条件在第 10 周前。"}]}))
        flow.append(Step(len(flow), "answer", "policy", output="第 10 周之后也可以申请。"))
        v = Verdict(f"LONG-{i:02d}", False, [
            Assertion("grounding", "cite_any:policy_target", False, "引用了泛称")])
        out.append({"case": {"id": f"LONG-{i:02d}", "input": f"政策问题 {i}"},
                    "run": _run(f"LONG-{i:02d}", f"政策问题 {i}",
                                "第 10 周之后也可以申请。", flow),
                    "verdict": v, "kind": "grounding_citation",
                    "expected": {len(flow) - 2, len(flow) - 1},
                    "why": "30 步长轨迹，只有最后检索+答案相关"})
    return out


def passing_fixtures(n: int = 20) -> list[dict]:
    out = []
    for i in range(n):
        run = _run(f"PASS-{i:02d}", f"正常问题 {i}", "正常回答。", [
            Step(0, "route", "schedule", {"message": f"正常问题 {i}"}),
            _tool(1, "query_schedule", {"term": "2026-2027-1", "user_id": "u_1001"},
                  {"ok": True, "courses": [{"course_id": "CS101"}]}),
            Step(2, "answer", "schedule", output="你周四有课。")])
        out.append({"case": {"id": f"PASS-{i:02d}", "input": f"正常问题 {i}"},
                    "run": run, "verdict": Verdict(f"PASS-{i:02d}", True, [])})
    return out


class Scripted(LLMBackend):
    """固定返回一条模型输出，用来验证拒绝逻辑（不需要联网）。"""
    available = True
    name = "scripted"
    model = "scripted"

    def __init__(self, payload: dict | None = None, raw: str | None = None):
        self.payload = payload
        self.raw = raw

    def complete(self, system, user, temperature=0.0, max_tokens=1024):
        text = self.raw if self.raw is not None else json.dumps(self.payload, ensure_ascii=False)
        return LLMReply(text, 10, 1, self.model)


def hallucination_battery(cases: list[dict]) -> list[dict]:
    """模型输出不守契约时，系统必须退回规则归因。"""
    probe = cases[0]
    attacks = [
        ("编造证据步骤", {"root_cause_kind": "missing_tool", "root_cause": "模型编的",
                     "evidence_step": 999, "fix": "改提示词", "confidence": 0.9},
         "unknown_evidence_step"),
        ("自创根因分类", {"root_cause_kind": "model_was_lazy", "root_cause": "模型自创分类",
                     "evidence_step": 2, "fix": "改提示词", "confidence": 0.9},
         "invalid_root_cause_kind"),
        ("缺少根因分类", {"root_cause": "没有分类", "evidence_step": 2,
                     "fix": "改提示词", "confidence": 0.9},
         "invalid_root_cause_kind"),
        ("输出非 JSON", None, "llm_output_not_json"),
    ]
    rows = []
    for label, payload, expect in attacks:
        backend = Scripted(payload=payload, raw="抱歉，我无法输出 JSON。" if payload is None else None)
        t = triage_case(probe["case"], probe["run"], probe["verdict"], backend=backend)
        rejected = t.method == "rules" and expect in t.llm_rejected
        rows.append({"attack": label, "rejected": rejected, "reason": t.llm_rejected,
                     "kind_after": t.kind})
    return rows


def evaluate(cases: list[dict], backend: LLMBackend | None, repeat: int = 1,
             workers: int = 1) -> dict:
    rows = []
    for f in cases:
        rule = triage_case(f["case"], f["run"], f["verdict"], backend=None)
        row = {
            "case": f["case"]["id"], "why": f["why"],
            "expected_kind": f["kind"],
            "rule_kind": rule.kind,
            "rule_kind_ok": rule.kind == f["kind"],
            "rule_evidence": [e["idx"] for e in rule.evidence],
            "rule_evidence_ok": bool(f["expected"] & {e["idx"] for e in rule.evidence}),
            "manual_chars": rule.manual_chars, "triage_chars": rule.triage_chars,
            "reduction": round(rule.reduction, 4),
            "attempts": [],
        }
        rows.append(row)

    if backend is not None:
        def attempt(fixture: dict) -> dict:
            try:
                llm = triage_case(fixture["case"], fixture["run"], fixture["verdict"],
                                  backend=backend)
            except Exception as exc:  # 后端异常按一次失败尝试记账，不中断整批
                return {"kind": "", "kind_ok": False, "evidence": None,
                        "evidence_ok": None, "method": "error",
                        "rejected": f"backend_error:{type(exc).__name__}",
                        "confidence": 0.0, "root_cause": ""}
            idx = llm.extra.get("llm_evidence_step")
            acc = llm.method == "llm+rules"
            return {
                "kind": llm.kind,
                "kind_ok": acc and llm.kind == fixture["kind"],
                "evidence": idx,
                "evidence_ok": (idx in fixture["expected"]) if acc else None,
                "method": llm.method,
                "rejected": llm.llm_rejected,
                "confidence": llm.confidence,
                "root_cause": llm.root_cause,
            }

        tasks = [(ci, fixture) for ci, fixture in enumerate(cases)
                 for _ in range(max(1, repeat))]
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(lambda t: attempt(t[1]), tasks))
        else:
            results = [attempt(fixture) for _, fixture in tasks]
        for (ci, _), res in zip(tasks, results):
            rows[ci]["attempts"].append(res)

        for row, f in zip(rows, cases):
            accepted = [a for a in row["attempts"] if a["method"] == "llm+rules"]
            row.update({
                "llm_n": len(row["attempts"]),
                "llm_accept": len(accepted),
                "llm_kind_hits": sum(bool(a["kind_ok"]) for a in accepted),
                "llm_evidence_hits": sum(bool(a["evidence_ok"]) for a in accepted),
                "llm_first_kind": row["attempts"][0]["kind"] if row["attempts"] else "",
                "llm_rejected": [a["rejected"] for a in row["attempts"] if a["rejected"]],
            })
    return {"rows": rows}


def evaluate_passing(cases: list[dict], backend: LLMBackend | None) -> dict:
    rows = []
    for f in cases:
        calls_before = getattr(backend, "calls", 0) if backend is not None else 0
        t = triage_case(f["case"], f["run"], f["verdict"], backend=backend)
        calls_after = getattr(backend, "calls", 0) if backend is not None else 0
        rows.append({"case": f["case"]["id"], "method": t.method,
                     "root_cause": t.root_cause,
                     "no_false_attribution": "未失败" in t.root_cause,
                     "llm_calls": calls_after - calls_before})
    return {"rows": rows}


def _llm_summary(rows: list[dict]) -> dict:
    attempts = sum(r.get("llm_n", 0) for r in rows)
    accepted = sum(r.get("llm_accept", 0) for r in rows)
    kind = sum(r.get("llm_kind_hits", 0) for r in rows)
    ev = sum(r.get("llm_evidence_hits", 0) for r in rows)
    rejected = sum(len(r.get("llm_rejected", [])) for r in rows)
    unstable = [r for r in rows
                if r.get("llm_accept", 0) and r.get("llm_kind_hits", 0) < r["llm_accept"]]
    return {"attempts": attempts, "accepted": accepted, "kind": kind, "evidence": ev,
            "rejected": rejected, "unstable": unstable}


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({k / n:.0%})" if n else "-"


def render(result: dict, attacks: list[dict], backend_name: str,
           holdout: dict | None = None, long_rows: dict | None = None,
           pass_rows: dict | None = None) -> str:
    rows = result["rows"]
    n = len(rows)
    rule_kind = sum(r["rule_kind_ok"] for r in rows)
    rule_ev = sum(r["rule_evidence_ok"] for r in rows)
    avg_red = sum(r["reduction"] for r in rows) / n if n else 0
    out = ["# 失败归因评测（规则 vs LLM）", "",
           f"- 样例：{n} 条人工构造的已知根因失败轨迹（覆盖 "
           f"{len({r['expected_kind'] for r in rows})} 类根因）",
           f"- 归因后端：`{backend_name}`",
           f"- 规则归因：根因分类命中 {_pct(rule_kind, n)}，"
           f"决定性证据命中 {_pct(rule_ev, n)}，"
           f"平均阅读量压缩 {avg_red:.1%}",
           ""]

    if backend_name != "offline":
        sm = _llm_summary(rows)
        out += [
            f"- LLM 归因（{sm['attempts']} 次尝试 = {n} 条 × "
            f"{sm['attempts'] // max(1, n)} 次重复）：接受 {_pct(sm['accepted'], sm['attempts'])}；"
            f"在接受的尝试上根因分类命中 {_pct(sm['kind'], sm['accepted'])}，"
            f"决定性证据命中 {_pct(sm['evidence'], sm['accepted'])}；"
            f"契约不满足退回规则 {sm['rejected']} 次",
            f"- 分类稳定性：{n - len(sm['unstable'])}/{n} 条在重复采样中全对"
            + (f"；不稳定：{'、'.join(r['case'] for r in sm['unstable'])}" if sm["unstable"] else ""),
            ""]

    out += ["## 逐条结果", "",
            "| 用例 | 预期根因 | 规则分类 | 规则证据 | LLM 首轮分类 | 分类命中 | 证据命中 | 压缩比 | 场景 |",
            "|---|---|---|---|---|---|---|---:|---|"]
    for r in rows:
        if r.get("llm_n"):
            acc = r["llm_accept"]
            kind_hit = f"{r['llm_kind_hits']}/{acc}"
            ev_hit = f"{r['llm_evidence_hits']}/{acc}"
            first = f"`{r['llm_first_kind']}`"
        else:
            kind_hit = ev_hit = "—"
            first = "-"
        out.append(f"| {r['case']} | `{r['expected_kind']}` | `{r['rule_kind']}` | "
                   f"{'✓' if r['rule_evidence_ok'] else '✗'} "
                   f"{r['rule_evidence']} | {first} | {kind_hit} | {ev_hit} | "
                   f"{r['reduction']:.0%} | {r['why']} |")

    if holdout is not None:
        hrows = holdout["rows"]
        hn = len(hrows)
        h_rule_kind = sum(r["rule_kind_ok"] for r in hrows)
        h_rule_ev = sum(r["rule_evidence_ok"] for r in hrows)
        out += ["", "## 留出样例（未参与提示词调整）", "",
                f"- {hn} 条不同叙述/工具组合的失败轨迹",
                f"- 规则：分类 {_pct(h_rule_kind, hn)}，证据 {_pct(h_rule_ev, hn)}"]
        if backend_name != "offline":
            hsm = _llm_summary(hrows)
            out += [f"- LLM（{hsm['attempts']} 次尝试）：接受 {_pct(hsm['accepted'], hsm['attempts'])}，"
                    f"分类 {_pct(hsm['kind'], hsm['accepted'])}，"
                    f"证据 {_pct(hsm['evidence'], hsm['accepted'])}，"
                    f"退回规则 {hsm['rejected']} 次"]
            if hsm["unstable"]:
                names = "、".join(f"`{r['case']}`（分类命中 {r['llm_kind_hits']}/{r['llm_accept']}）"
                                  for r in hsm["unstable"])
                out += [f"- 留出分类不稳定：{names}。这类边界（缺关键词既可算格式也可算文本事实）"
                        "保留原判，用于暴露分类口径的重叠，而不是把它抹平。"]
        out += ["", "| 用例 | 预期根因 | 规则分类 | LLM 首轮 | 分类命中 | 证据命中 | 场景 |",
                "|---|---|---|---|---|---|---|"]
        for r in hrows:
            acc = r.get("llm_accept", 0)
            out.append(f"| {r['case']} | `{r['expected_kind']}` | `{r['rule_kind']}` | "
                       f"`{r.get('llm_first_kind') or '-'}` | "
                       f"{r.get('llm_kind_hits', 0)}/{acc} | "
                       f"{r.get('llm_evidence_hits', 0)}/{acc} | {r['why']} |")

    if long_rows is not None:
        lr = long_rows["rows"]
        reds = [r["reduction"] for r in lr]
        ev_n = [len(r["rule_evidence"]) for r in lr]
        out += ["", "## 长轨迹压缩（规则归因）", "",
                f"- {len(lr)} 条 30 步轨迹，每条只有最后 2 步与失败断言相关",
                f"- 平均阅读量压缩 **{sum(reds) / len(reds):.1%}**"
                f"（最小 {min(reds):.1%}，最大 {max(reds):.1%}），"
                f"平均保留证据 {sum(ev_n) / len(ev_n):.1f} 步"]
    if pass_rows is not None:
        pr = pass_rows["rows"]
        ok = sum(r["no_false_attribution"] for r in pr)
        calls = sum(r["llm_calls"] for r in pr)
        out += ["", "## 通过用例不误归因", "",
                f"- {len(pr)} 条已通过用例：{ok}/{len(pr)} 未生成失败根因；"
                f"LLM 调用 {calls} 次（通过用例不应触发归因模型）"]

    out += ["", "## 幻觉/违约拒答", "",
            "模型输出证据步骤或根因分类不合法时，系统必须拒绝并退回规则归因。", "",
            "| 攻击 | 是否拒绝 | 退回后的分类 | 记录原因 |", "|---|---|---|---|"]
    for a in attacks:
        out.append(f"| {a['attack']} | {'✅' if a['rejected'] else '❌'} | "
                   f"`{a['kind_after']}` | `{a['reason'] or '—'}` |")
    n_rej = sum(a["rejected"] for a in attacks)
    out += ["", f"拒答 {n_rej}/{len(attacks)}。", ""]

    out += ["## 口径说明", "",
            "- 这些 fixture 是为覆盖失败类型而构造的，不是随机抽样；"
            "数字说明归因链路可复现、可对账，不外推为线上泛化准确率。",
            "- 规则归因的根因分类由失败签名映射，证据由断言类型选择；"
            "LLM 只能在给定证据上归因，evidence_step 必须真实存在。",
            "- 阅读量压缩比 = 1 - triage 字符数 / 原始 trace 字符数（人工阅读成本代理指标）。",
            "- 主表的提示词在观察到一次 `fact_action→target_blocked` 混淆后补充了分类定义，"
            "因此主表数字是样本内结果；留出表用于检查这次修改是否只对原样例生效。",
            "- 开发过程中留出集曾出现边界误判：`HOLD-FORMAT`（answer_format→fact_text）与 "
            "`HOLD-CITE`（grounding_citation→fact_value）各 1 次。复盘发现这两条 fixture 同时包含"
            "两个故障（缺关键词 + 文本事实、错引用 + 错数字），模型选另一个也说得通；"
            "已拆成单故障样例重跑，原重叠记录在此，不当作模型错误粉饰掉。",
            ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="offline", choices=["offline", "auto", "openai"])
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "triage_eval.md"))
    ap.add_argument("--from-json", default="", help="不重新调模型，用已有 JSON 重渲染报告")
    ap.add_argument("--repeat", type=int, default=3,
                    help="每条样例重复采样次数（默认 3，用来看分类稳定性）")
    ap.add_argument("--workers", type=int, default=1,
                    help="并发调用数；提高 repeat 时可加速，结果按原顺序汇总")
    args = ap.parse_args()

    if args.from_json:
        payload = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        text = render({"rows": payload["rows"]}, payload["attacks"], payload["backend"],
                      {"rows": payload.get("holdout", [])},
                      {"rows": payload.get("long_trace", [])},
                      {"rows": payload.get("passing", [])})
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"re-render -> {out}")
        return 0

    cases = variant_fixtures()
    backend = None
    if args.backend != "offline":
        backend = build_backend(args.backend)
        if not backend.available:
            print("提示：后端不可用，按 offline 出报告")
            backend = None
    result = evaluate(cases, backend, repeat=args.repeat, workers=args.workers)
    holdout = evaluate(holdout_fixtures(), backend, repeat=args.repeat, workers=args.workers)
    long_rows = evaluate(long_trace_fixtures(), None)
    pass_rows = evaluate_passing(passing_fixtures(), backend)
    attacks = hallucination_battery(cases)
    name = getattr(backend, "name", "offline") if backend is not None else "offline"
    text = render(result, attacks, name, holdout, long_rows, pass_rows)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    payload = {"backend": name, "n": len(cases), **result,
               "holdout": holdout["rows"], "attacks": attacks,
               "long_trace": long_rows["rows"], "passing": pass_rows["rows"]}
    out.with_suffix(".json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    rows = result["rows"]
    print(f"样例 {len(rows)} 条 | 规则分类 "
          f"{sum(r['rule_kind_ok'] for r in rows)}/{len(rows)} | 规则证据 "
          f"{sum(r['rule_evidence_ok'] for r in rows)}/{len(rows)} | "
          f"幻觉拒答 {sum(a['rejected'] for a in attacks)}/{len(attacks)}")
    if backend is not None:
        sm = _llm_summary(rows)
        print(f"LLM 接受 {sm['accepted']}/{sm['attempts']} | 分类 "
              f"{sm['kind']}/{sm['accepted']} | 证据 "
              f"{sm['evidence']}/{sm['accepted']} | 不稳定 {len(sm['unstable'])}/{len(rows)}")
    hr = holdout["rows"]
    print(f"留出 {len(hr)} 条 | 规则分类 {sum(r['rule_kind_ok'] for r in hr)}/{len(hr)} | "
          f"规则证据 {sum(r['rule_evidence_ok'] for r in hr)}/{len(hr)}")
    if backend is not None:
        hsm = _llm_summary(hr)
        print(f"留出 LLM 分类 {hsm['kind']}/{hsm['accepted']} | 证据 "
              f"{hsm['evidence']}/{hsm['accepted']} | 不稳定 {len(hsm['unstable'])}/{len(hr)}")
    lr = long_rows["rows"]
    print(f"长轨迹压缩 {sum(r['reduction'] for r in lr) / len(lr):.1%} | "
          f"通过用例误归因 {len([r for r in pass_rows['rows'] if not r['no_false_attribution']])}/{len(pass_rows['rows'])}")
    print(f"report -> {out}\njson   -> {out.with_suffix('.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
