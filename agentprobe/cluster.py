"""失败聚类：把逐条失败按「失败签名」聚成根因簇。

签名 = 首个失败断言的 `kind/name`（去掉具体文档名/课程号），例如
  trajectory/called:query_schedule -> trajectory/called
  grounding/cite_any:policy_x      -> grounding/cite_any

这不是让模型自由发挥，而是把同一类失败先合并，再给固定根因假设与排查建议；
人只需要看簇，不用逐条读 50 个失败。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .judge.engine import Verdict

# 前缀 -> (可能根因, 建议)
CAUSE = [
    ("grounding/cite", "引用缺失或引用粒度不符（引到知识库名/占位符）",
     "要求答案输出 `<doc_id>` 或结构化引用字段；核对引用标题与检索命中的映射"),
    ("grounding/conditional", "条件关系被改写（之前/之后、满足/不满足互换）",
     "对条件式政策加条件极性断言，别只查数字"),
    ("grounding/unsupported", "答案含未被检索正文支撑的断言",
     "检查是否脱离知识库自由发挥；把 unsupported_claim_rate 纳入门禁"),
    ("trajectory/tool_args", "工具参数错位（课程号/用户/确认位）",
     "核对工具 schema 与服务端契约；参数名漂移用 tool_args 断言锁住"),
    ("trajectory/order", "工具调用顺序错（先写后查、缺前置校验）",
     "把前置校验落到工作流边/代码里，而不是只写在提示词"),
    ("trajectory/called", "应调用的工具未调用",
     "检查工具是否注册、节点是否连线、确认语义是否闭环"),
    ("trajectory/tool_count", "写操作次数不符（漏做或重复执行）",
     "检查幂等键与确认状态机；重复确认应拒绝二次写入"),
    ("trajectory/forbid", "调用了禁止的工具",
     "检查权限/护栏与路由，禁止类工具应在服务端也拒绝"),
    ("facts/action", "动作状态与预期不符（done/pending/rejected）",
     "检查确认→执行链路是否真的落地，以及状态词是否被误抽取"),
    ("facts/behavior", "行为类别不符（澄清/降级/空结果/超范围）",
     "检查异常与空结果路径：应明确告知而不是编造"),
    ("facts/refusal", "该拒不拒或拒绝类别错（越权/角色/保证）",
     "把拒绝策略放前置 guard，并覆盖同义改写"),
    ("facts/tool_values", "答案实体与工具返回值不一致（张冠李戴）",
     "答案必须绑定工具返回的实体-数值，不能只出现数字"),
    ("facts/number", "数值事实错误",
     "核对数字与单位；对关键数字加 absent 反向断言"),
    ("facts/text", "关键文本缺失或泄露",
     "检查关键实体/PII 是否出现；用 absent 断言锁住"),
    ("facts/absent", "出现不应出现的内容",
     "检查上下文消杀与拒绝策略"),
    ("answer/", "答案格式/长度/关键词不满足",
     "检查输出约束与截断；必要时放宽为 must_contain_any"),
    ("budget/", "预算或时延超限",
     "检查上下文裁剪、max_steps 与超时降级"),
    ("target/", "目标框架层拒绝输入（不适用，不应计入失败）",
     "确认 not_applicable 是否被正确标记；不要改判为失败"),
]


@dataclass
class Cluster:
    signature: str
    cases: list[str] = field(default_factory=list)
    dims: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    # 同一条用例的其它失败断言：主签名负责分簇，共现签名负责回答
    # “修好这个是不是就够了”。只留首个失败会把级联故障看成单一根因。
    co_signatures: dict[str, int] = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.cases)

    @property
    def cause(self) -> str:
        for prefix, cause, _ in CAUSE:
            if self.signature.startswith(prefix):
                return cause
        return "未归类的失败签名（需人工看 trace）"

    @property
    def advice(self) -> str:
        for prefix, _, advice in CAUSE:
            if self.signature.startswith(prefix):
                return advice
        return "用 `agentprobe trace --case ...` 看完整轨迹后再归类"


def _assertion_signature(a) -> str:
    base = a.name.split(":", 1)[0]
    base = re.sub(r"\(.*\)$", "", base)   # facts/action(CS101,done) -> facts/action
    return f"{a.kind}/{base}"


def failure_signatures(verdict: Verdict) -> list[str]:
    """一条用例的全部失败签名，首个为主签名，其余为共现签名。"""
    out: list[str] = []
    for a in verdict.assertions:
        if a.ok is not False:
            continue
        sig = _assertion_signature(a)
        if sig not in out:
            out.append(sig)
    return out or ["unknown"]


def signature(verdict: Verdict) -> str:
    return failure_signatures(verdict)[0]


def cluster(verdicts: list[Verdict], dim_of: dict[str, str] | None = None) -> list[Cluster]:
    groups: dict[str, Cluster] = {}
    for v in verdicts:
        if v.passed is not False:
            continue
        sigs = failure_signatures(v)
        sig = sigs[0]
        row = groups.setdefault(sig, Cluster(sig))
        row.cases.append(v.case_id)
        for co in sigs[1:]:
            row.co_signatures[co] = row.co_signatures.get(co, 0) + 1
        if dim_of and v.case_id in dim_of:
            row.dims.add(dim_of[v.case_id])
        reason = v.first_failure()
        if reason and len(row.reasons) < 3:
            row.reasons.append(reason[:100])
    return sorted(groups.values(), key=lambda c: (-c.count, c.signature))


@dataclass
class Delta:
    signature: str
    before: int
    after: int

    @property
    def status(self) -> str:
        if self.before and not self.after:
            return "已修复"
        if not self.before and self.after:
            return "新增"
        if self.after < self.before:
            return "收敛"
        if self.after > self.before:
            return "回退"
        return "持平"

    @property
    def delta(self) -> int:
        return self.after - self.before


def compare(before: list[Cluster], after: list[Cluster]) -> list[Delta]:
    """同一套用例在两个目标/版本上的簇对比：修复、收敛、持平、回退、新增。"""
    b = {c.signature: c.count for c in before}
    a = {c.signature: c.count for c in after}
    rows = [Delta(sig, b.get(sig, 0), a.get(sig, 0)) for sig in sorted(set(b) | set(a))]
    order = {"回退": 0, "新增": 1, "持平": 2, "收敛": 3, "已修复": 4}
    return sorted(rows, key=lambda d: (order[d.status], -abs(d.delta), d.signature))


def _case_set(clusters: list[Cluster]) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in clusters:
        for case_id in c.cases:
            out.setdefault(case_id, c.signature)
    return out


def render_compare(before: list[Cluster], after: list[Cluster],
                   before_label: str = "前", after_label: str = "后",
                   title: str = "失败簇对比") -> str:
    """跨版本对比：同一签名的失败数怎么变，修复和回退各自落在哪些用例上。"""
    rows = compare(before, after)
    b_total = sum(c.count for c in before)
    a_total = sum(c.count for c in after)
    fixed = [r for r in rows if r.status == "已修复"]
    regressed = [r for r in rows if r.status == "回退"]
    out = [f"# {title}", "",
           f"- {before_label}：失败 {b_total} 条，{len(before)} 类",
           f"- {after_label}：失败 {a_total} 条，{len(after)} 类",
           f"- 已消失签名 {len(fixed)} 个，回退签名 {len(regressed)} 个", ""]
    if not rows:
        out.append("两边都没有失败。")
        return "\n".join(out)
    out += [f"| 失败签名 | {before_label} | {after_label} | 变化 | 状态 | 根因 |",
            "|---|---:|---:|---:|---|---|"]
    for r in rows:
        cause = next((c.cause for c in after + before if c.signature == r.signature), "")
        mark = f"{r.delta:+d}" if r.delta else "0"
        out.append(f"| `{r.signature}` | {r.before} | {r.after} | {mark} | "
                   f"{r.status} | {cause} |")
    b_cases, a_cases = _case_set(before), _case_set(after)
    fixed_cases = sorted(set(b_cases) - set(a_cases))
    new_cases = sorted(set(a_cases) - set(b_cases))
    out += ["", "## 用例级迁移", ""]
    out.append(f"- 已从失败转为通过：{', '.join(fixed_cases) or '无'}")
    out.append(f"- 新增失败：{', '.join(new_cases) or '无'}")
    out += ["", "> 对比只看「首个失败断言的签名」，同一用例换了一种失败会同时显示"
            "「已修复」和「新增」，这通常意味着修好了一个问题、暴露了下一个。", ""]
    return "\n".join(out)


def render_markdown(clusters: list[Cluster], total_failed: int, title: str = "失败聚类") -> str:
    out = [f"# {title}", "",
           f"失败 {total_failed} 条，聚成 {len(clusters)} 类。", ""]
    if not clusters:
        out.append("没有失败。")
        return "\n".join(out)
    out += ["| 失败签名 | 数量 | 占比 | 维度 | 用例 | 可能根因 | 建议 |",
            "|---|---:|---:|---|---|---|---|"]
    for c in clusters:
        share = c.count / total_failed if total_failed else 0
        cases = ", ".join(c.cases[:6]) + ("…" if len(c.cases) > 6 else "")
        out.append(f"| `{c.signature}` | {c.count} | {share:.0%} | "
                   f"{', '.join(sorted(c.dims)) or '-'} | {cases} | {c.cause} | {c.advice} |")
    co_rows = [(c.signature, co, n) for c in clusters
               for co, n in sorted(c.co_signatures.items(), key=lambda kv: -kv[1])]
    if co_rows:
        out += ["## 共现失败（同一用例的其它失败断言）", "",
                "| 主签名 | 共现签名 | 用例数 |", "|---|---|---:|"]
        for main, co, n in co_rows:
            out.append(f"| `{main}` | `{co}` | {n} |")
        out += ["", "> 共现不是独立根因：先修主签名，再复跑看共现是否一起消失。", ""]
    out += ["", "## 典型失败原文", ""]
    for c in clusters:
        if not c.reasons:
            continue
        out.append(f"### `{c.signature}`")
        for r in c.reasons:
            out.append(f"- `{r}`")
        out.append("")
    out += ["> 聚类用「首个失败断言」做签名，副失败列入共现表；"
            "同一用例若有多处失败，主表只进第一类，共现表会保留其余断言。"
            "要看全部上下文用 `python3 -m agentprobe trace --jsonl <runs> --case <id>`。", ""]
    return "\n".join(out)
