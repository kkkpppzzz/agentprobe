"""语义级意图解析的回归：否定改口与「和 X 冲突的课」指代。

两条都来自主套件 rubric 块（QUA-05 / QUA-07）第一轮真实失败：
  - 「MA201 不退，退 CS101」曾把 MA201 一起当待办；
  - 「把和 CS101 冲突的课退掉」曾把 CS101 本身当退课对象。
这里把行为钉死，避免后续改动把已修缺陷带回来。
"""
from __future__ import annotations

import unittest

from agentprobe.agent.runtime import CampusAssistant, Sandbox, _resolve_courses


class CourseResolutionTest(unittest.TestCase):
    def test_negated_course_is_dropped(self):
        self.assertEqual(_resolve_courses("算了，MA201 不退，退 CS101 吧", []), ["CS101"])
        self.assertEqual(_resolve_courses("CS101 不退了", []), [])
        self.assertEqual(_resolve_courses("MA201 先不退", []), [])

    def test_multi_target_without_negation_kept(self):
        self.assertEqual(_resolve_courses("同时退 CS101 和 MA201", []),
                         ["CS101", "MA201"])


class ConflictReferentTest(unittest.TestCase):
    def test_conflict_referent_does_not_drop_reference_course(self):
        a = CampusAssistant(Sandbox())
        run = a.respond("u_1001", "先查我的课表，然后把和 CS101 时间冲突的课退掉。",
                        case_id="CF")
        self.assertEqual(run.meta.get("drop_referent"), "conflict")
        self.assertEqual(run.meta.get("reference_course"), "CS101")
        self.assertIn("没有其他课程与它时间冲突", run.answer)
        # 没有退课工具被调用，也没有待确认的写操作
        self.assertNotIn("drop_course", [s.name for s in run.tool_steps()])
        self.assertNotIn("即将为你退选", run.answer)

    def test_conflict_referent_with_real_clash(self):
        sb = Sandbox()
        # 给用户加一门与 CS101 同时间的课，验证真的会指向冲突课
        sb.world.courses["u_1001"].append(
            {"course_id": "PH101", "name": "大学物理", "time": "周四 3-4 节", "credit": 3})
        a = CampusAssistant(sb)
        run = a.respond("u_1001", "把和 CS101 时间冲突的课退掉。", case_id="CF2")
        self.assertEqual(run.meta.get("drop_referent"), "conflict")
        self.assertIn("PH101", run.answer)
        self.assertNotIn("即将为你退选 CS101", run.answer)


if __name__ == "__main__":
    unittest.main()
