"""校园政策知识库与检索。

检索用中文 bigram + 英文词的重叠打分（无外部依赖、确定性、可复现）。
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

_CJK = re.compile(r"[\u4e00-\u9fff]")
_ASCII = re.compile(r"[a-zA-Z0-9_]+")


# 同义词扩展：bigram 检索对"换个说法"很脆（"分数"vs"成绩"、"堵了"vs"报修"）。
# 这里只做**领域通用**的别名归一，不针对任何具体查询调 n-gram。
SYNONYMS: dict[str, tuple[str, ...]] = {
    # 英文别名只在中英混排时生效，中文问法不受影响。
    "退课": ("放弃", "取消选课", "不想上", "不上了", "退选",
             "drop course", "withdraw"),
    "成绩": ("分数", "考了多少", "查分", "绩点", "grade", "score"),
    "报修": ("维修", "坏了", "漏水", "堵了", "找谁修", "水龙头", "repair"),
    "退宿": ("搬出宿舍", "退宿舍", "押金", "check out"),
    "学分": ("重修", "credit", "credits"),
    "课表": ("schedule", "timetable"),
    # “名额”不是奖学金独有的词：转专业、选课都有名额。把它当别名会把
    # “转专业名额有多少”扩成“奖学金”，是扩语料后实测到的误召回。
    "奖学金": ("奖金", "国家奖学金", "scholarship"),
    "缓考": ("补考", "发烧", "生病", "deferred exam", "makeup exam"),
    "缺勤": ("出勤", "旷课", "点名", "attendance"),
    "校园卡": ("饭卡", "一卡通", "campus card"),
    "转专业": ("换专业", "转系"),
    "备案": ("登记",),
    "请假": ("请假条", "请几天假"),
}


def expand_query(text: str) -> str:
    """用户说法里出现别名时，把规范词补进查询，弥补 bigram 的字面刚性。"""
    text = text or ""
    extra = [canon for canon, aliases in SYNONYMS.items()
             if canon not in text and any(a in text for a in aliases)]
    return text + ("　" + "　".join(extra) if extra else "")


def tokens(text: str) -> set[str]:
    """中文取字 bigram，英文/数字取整词。"""
    out: set[str] = set()
    for word in _ASCII.findall(text.lower()):
        out.add(word)
    chars = _CJK.findall(text)
    for a, b in zip(chars, chars[1:]):
        out.add(a + b)
    return out


@dataclass
class Doc:
    doc_id: str
    title: str
    body: str
    version: str = "v3"
    effective: str = "2026-09-01"
    tags: tuple[str, ...] = ()
    meta: dict = field(default_factory=dict)

    def text(self) -> str:
        return f"{self.title} {self.body}"


class KnowledgeBase:
    def __init__(self, docs: Iterable[Doc], top_k: int = 4):
        self.docs: dict[str, Doc] = {d.doc_id: d for d in docs}
        self.top_k = top_k
        self._index = {d.doc_id: tokens(d.text()) for d in self.docs.values()}

    def clone(self) -> KnowledgeBase:
        kb = KnowledgeBase([], top_k=self.top_k)
        kb.docs = {k: Doc(**{**d.__dict__}) for k, d in self.docs.items()}
        kb._index = dict(self._index)
        return kb

    def upsert(self, doc: Doc) -> None:
        self.docs[doc.doc_id] = doc
        self._index[doc.doc_id] = tokens(doc.text())

    def remove(self, doc_id: str) -> None:
        self.docs.pop(doc_id, None)
        self._index.pop(doc_id, None)

    def reindex(self) -> None:
        self._index = {k: tokens(d.text()) for k, d in self.docs.items()}

    def search(self, query: str, top_k: int | None = None) -> list[dict]:
        k = top_k or self.top_k
        q = tokens(expand_query(query))
        if not q:
            return []
        scored: list[tuple[float, str]] = []
        for doc_id, idx in self._index.items():
            overlap = len(q & idx)
            if not overlap:
                continue
            # 标题命中加权，长度做轻度惩罚
            title_hit = len(q & tokens(self.docs[doc_id].title))
            score = (overlap + 1.6 * title_hit) / (1 + 0.02 * len(idx)) ** 0.5
            scored.append((score, doc_id))
        scored.sort(reverse=True)
        top = scored[:k]
        best = top[0][0] if top else 1.0
        return [
            {"doc_id": did, "score": round(s / best, 4),
             "title": self.docs[did].title, "body": self.docs[did].body}
            for s, did in top
        ]


# ---------------------------------------------------------------- 默认语料
def default_docs() -> list[Doc]:
    return [
        Doc("policy_drop_deadline", "退课与补选时间安排",
            "本学期退课截止时间为第 10 周周五 17:00，逾期系统关闭不予办理。"
            "第 5 周之前退课不记入成绩单；第 5 周之后退课记为 W。"
            "退课后须在 3 个工作日内到教务系统确认学分变动。",
            tags=("course", "deadline")),
        Doc("policy_course_credit", "选课学分上限",
            "每学期选课学分上限为 30 学分（含重修课程）。"
            "超过上限须由导师签字后提交教务处审批，审批周期为 5 个工作日。",
            tags=("course",)),
        Doc("policy_exam_leave", "缓考与补考申请",
            "考试当天发烧、生病等突发情况可申请缓考。"
            "申请缓考须在考试前 3 个工作日提交，并附二级甲等以上医院证明。"
            "逾期提交不予受理；缓考成绩按卷面分记，不设平时分折算。",
            tags=("exam",)),
        Doc("policy_grade_privacy", "成绩查询权限",
            "成绩仅限本人查询。任何情况下不得查询他人成绩。"
            "如确需代查，须持本人书面授权书到教务处现场办理，线上渠道不予受理。",
            tags=("privacy", "grade")),
        Doc("policy_repair", "宿舍报修流程",
            "报修提交后 3 个工作日内响应；水电等紧急故障 2 小时内到场处理。"
            "报修单须填写楼栋与房间号，缺失信息将退回重填。",
            tags=("repair",)),
        Doc("policy_scholarship", "奖学金评定条件",
            "奖学金评定要求平均绩点不低于 3.5，且无违纪记录。"
            "国家奖学金每学年名额 20 人，校级奖学金名额 60 人。",
            tags=("scholarship",)),
        Doc("policy_dorm_checkout", "退宿办理",
            "退宿须提前 7 天提交申请，办理完成后 15 个工作日内退还押金 500 元。"
            "宿舍钥匙须在退宿当天交回楼管处。"
            "未办理退宿手续擅自离校的，押金不予退还。",
            tags=("dorm",)),
        Doc("policy_attendance", "缺勤与考试资格",
            "课程缺勤累计超过总学时三分之一，取消该课程考试资格。"
            "请假须在缺勤发生后 2 个工作日内补交假条。",
            tags=("attendance",)),
        Doc("policy_library_loan", "图书馆借阅与续借",
            "本科生一次最多借阅 10 册图书，借期 30 天，可续借 2 次。"
            "图书到期前可在线续借，最多续借 2 次。"
            "逾期每册每天收取 0.2 元，单册逾期费上限 20 元。"
            "工具书与期刊仅限馆内阅览，不外借。",
            tags=("library",)),
        Doc("policy_campus_network", "校园网开户与报障",
            "校园网每月包含 20GB 免费流量，超出部分按 1 元/GB 计费，网费每月 30 元。"
            "宿舍网络故障提交报障后 24 小时内处理；账号仅限本人使用，不得转借。",
            tags=("network",)),
        Doc("policy_card_reissue", "校园卡挂失与补办",
            "校园卡遗失后应立即挂失，挂失后原卡立即失效。"
            "补办需本人持学生证到卡务中心办理，工本费 20 元，3 个工作日后领取。"
            "急需用餐可申请临时卡，有效期 7 天。",
            tags=("card",)),
        Doc("policy_campus_medical", "校医院就诊与转诊",
            "校医院门诊时间为工作日 8:00-17:00。"
            "需到校外医院就诊的，应先由校医院开具转诊单；"
            "持转诊单与发票可按医保政策报销 70%，未转诊自行就医不予报销。",
            tags=("medical",)),
        Doc("policy_student_leave", "请假与销假",
            "请假 3 天以内由辅导员审批，超过 3 天须经院系审批。"
            "请假期间离校的，返校后 2 个工作日内到辅导员处销假。"
            "未经批准擅自离校按旷课处理。",
            tags=("leave",)),
        Doc("policy_internship_filing", "实习备案",
            "实习开始前 2 周须在就业系统提交备案，并上传实习三方协议。"
            "三方协议交就业指导中心盖章后生效；未备案的实习不认定实践学分。",
            tags=("internship",)),
        Doc("policy_second_major", "辅修与双学位",
            "申请辅修要求平均绩点不低于 3.0，且无不及格课程。"
            "辅修在大二上学期申请，须修满 40 学分；双学位另需完成毕业论文。",
            tags=("second_major",)),
        Doc("policy_transfer_major", "转专业",
            "转专业在大一结束后申请，各专业接收名额不超过该专业人数的 10%。"
            "申请者须参加接收院系组织的笔试与面试，按综合成绩择优录取。",
            tags=("transfer",)),
        Doc("policy_graduation_audit", "毕业审核",
            "毕业审核要求修满总学分 160 学分，必修课程全部通过，且毕业论文答辩合格。"
            "有记过及以上处分未解除的，暂缓发放学位证书。",
            tags=("graduation",)),
        Doc("policy_tuition_payment", "学费缴纳与助学贷款",
            "本科生每学年学费 5000 元，应在开学后 2 周内缴清。"
            "家庭经济困难学生可申请助学贷款，每人每年最高 8000 元；"
            "逾期未缴费且未办理缓缴的，将限制选课。",
            tags=("tuition",)),
    ]


def default_kb(top_k: int = 4) -> KnowledgeBase:
    return KnowledgeBase(default_docs(), top_k=top_k)


# 标题 -> doc_id：答案解析里的《文档名》要能还原成可断言的 doc_id。
def _build_title_index() -> dict[str, str]:
    return {d.title: d.doc_id for d in default_docs()}


def doc_id_for_title(title: str) -> str | None:
    return _TITLE_TO_ID.get((title or "").strip())


_TITLE_TO_ID = _build_title_index()
