"""把判定导出成 JUnit XML：让智能体测试直接进现有 CI 看板。"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import yaml


def build(suite_path: str, verdicts: dict[str, dict], name: str = "agentprobe") -> ET.Element:
    with open(suite_path, encoding="utf-8") as fh:
        suite = yaml.safe_load(fh)
    cases = suite["cases"]
    tests = len(cases)
    failures = sum(1 for c in cases if (verdicts.get(c["id"]) or {}).get("passed") is False)
    skipped = sum(1 for c in cases
                  if c["id"] not in verdicts
                  or (verdicts[c["id"]].get("passed") is None))
    root = ET.Element("testsuite", {
        "name": name, "tests": str(tests), "failures": str(failures),
        "errors": "0", "skipped": str(skipped),
    })
    for case in cases:
        cid = case["id"]
        rec = verdicts.get(cid)
        test = ET.SubElement(root, "testcase", {
            "classname": str(case.get("dim") or "agentprobe"),
            "name": cid,
        })
        if rec is None:
            ET.SubElement(test, "skipped", {"message": "no verdict"})
            continue
        if rec.get("not_applicable"):
            ET.SubElement(test, "skipped", {"message": rec.get("reason") or "not applicable"})
        elif rec.get("passed") is False:
            ET.SubElement(test, "failure", {
                "message": rec.get("reason") or "assertion failed",
                "type": "assertion",
            })
        elif rec.get("passed") is None:
            ET.SubElement(test, "skipped", {"message": rec.get("reason") or "undetermined"})
        else:
            out = ET.SubElement(test, "system-out")
            out.text = rec.get("reason") or "passed"
    return root


def write(suite_path: str, verdicts: dict[str, dict], out: str,
          name: str = "agentprobe") -> str:
    root = build(suite_path, verdicts, name)
    tree = ET.ElementTree(root)
    tree.write(out, encoding="utf-8", xml_declaration=True)
    return out


__all__ = ["build", "write"]
