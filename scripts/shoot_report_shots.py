"""为作品介绍文档拍真实截图：终端章节与两个界面（测试台、Dify 控制台）。

依赖：
    终端：Xvfb / xterm / xdotool / ffmpeg
    界面：/tmp/pwvenv 里的 playwright + Chromium（PLAYWRIGHT_BROWSERS_PATH=/tmp/pw）
    服务：agentprobe serve --port 8123 --backend offline；本机 Dify（api 5001 / web 3000）

用法：
    python3 scripts/shoot_report_shots.py term      # 终端截图
    PLAYWRIGHT_BROWSERS_PATH=/tmp/pw /tmp/pwvenv/bin/python \
        scripts/shoot_report_shots.py ui            # 界面截图
输出：demos/shots/*.png（1920×1080 或终端窗口原尺寸）
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demos" / "shots"
DISP = ":88"
FONT, FS, GEOM = "Noto Sans Mono", "15", "124x35"
RC = Path("/tmp/shots_bashrc")

TERM_SHOTS = [
    # (文件名, [(命令, 等待秒), ...])
    ("term_suite.png", [
        ("python3 -m agentprobe run --backend offline --jobs 4 "
         "--suite suites/campus_core.yaml --jsonl /tmp/shot_core.jsonl", 34.0),
    ]),
    ("term_trace.png", [
        ("python3 -m agentprobe trace --jsonl /tmp/shot_core.jsonl --case FUNC-01", 6.0),
    ]),
    ("term_triage.png", [
        ("python3 -m agentprobe triage --jsonl experiments/runs_dify_v3_campus_core.jsonl "
         "--case FUNC-03 --backend offline", 8.0),
    ]),
    ("term_mutate.png", [
        ("python3 -m agentprobe mutate --backend offline --suite suites/planning_recovery.yaml", 22.0),
    ]),
    ("term_defect.png", [
        ("python3 scripts/eval_defect_injection.py && "
         "sed -n 1,26p experiments/report/defect_injection.md", 20.0),
    ]),
    ("term_kblint.png", [
        ("make kb-lint-dir >/dev/null && sed -n 1,28p experiments/report/kb_lint_dir.md", 8.0),
    ]),
    ("term_gen.png", [
        ("sed -n 1,30p experiments/gen/online_generation_v3.md", 4.0),
    ]),
    ("term_evidence.png", [
        ("python3 scripts/evidence_index.py --check && "
         "sed -n 1,22p experiments/report/evidence_index.md", 6.0),
    ]),
    ("term_scorecard.png", [
        ("sed -n 1,17p experiments/report/capability_scorecard.md", 4.0),
    ]),
    ("term_matrix.png", [
        ("sed -n 1,20p experiments/report/coverage_matrix.md", 4.0),
    ]),
]


def sh(cmd, **kw):
    return subprocess.run(cmd, check=kw.pop("check", True), **kw)


def ensure_xvfb() -> None:
    if sh(["xdpyinfo", "-display", DISP], check=False,
          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        return
    lock = Path(f"/tmp/.X{DISP[1:]}-lock")
    if lock.exists():
        lock.unlink()
    subprocess.Popen(["setsid", "Xvfb", DISP, "-screen", "0", "1920x1080x24", "-ac",
                      "-nolisten", "tcp"], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        time.sleep(0.25)
        if sh(["xdpyinfo", "-display", DISP], check=False, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL).returncode == 0:
            return
    raise SystemExit("Xvfb 起不来")


def start_xterm() -> str:
    RC.write_text(f"cd {ROOT}\n"
                  "PS1='\\[\\e[1;36m\\]agentprobe\\[\\e[0m\\] \\[\\e[1;33m\\]\\W\\[\\e[0m\\]$ '\n"
                  "export TERM=xterm-256color LANG=C.UTF-8\nclear\n", encoding="utf-8")
    sh(["pkill", "-x", "xterm"], check=False)
    time.sleep(0.6)
    subprocess.Popen(["setsid", "xterm", "-fa", FONT, "-fs", FS, "-bg", "#101014",
                      "-fg", "#e8e8e8", "-geometry", f"{GEOM}+0+0",
                      "-e", "bash", "--rcfile", str(RC), "-i"],
                     env=dict(os.environ, DISPLAY=DISP), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(1.8)
    out = sh(["xdotool", "search", "--class", "xterm"], capture_output=True, text=True,
             env=dict(os.environ, DISPLAY=DISP)).stdout
    ids = [x for x in out.split() if x]
    if not ids:
        raise SystemExit("找不到 xterm 窗口")
    return ids[-1]


def type_cmd(wid: str, text: str) -> None:
    env = dict(os.environ, DISPLAY=DISP)
    sh(["xdotool", "windowfocus", wid], env=env, check=False)
    sh(["xdotool", "type", "--window", wid, "--delay", "4", "--clearmodifiers", text], env=env)
    time.sleep(0.25)
    sh(["xdotool", "key", "--window", wid, "Return"], env=env)


def main() -> int:
    what = sys.argv[1] if len(sys.argv) > 1 else "term"
    if what == "term":
        ensure_xvfb()
        only = sys.argv[2] if len(sys.argv) > 2 else None
        OUT.mkdir(parents=True, exist_ok=True)
        for fname, cmds in TERM_SHOTS:
            if only and fname != only:
                continue
            wid = start_xterm()
            for cmd, wait in cmds:
                type_cmd(wid, cmd)
                time.sleep(wait)
            sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "x11grab",
                "-draw_mouse", "0", "-video_size", "1834x1054", "-i", f"{DISP}+0,0",
                "-frames:v", "1", str(OUT / fname)])
            print(f"{fname} ok")
        sh(["pkill", "-x", "xterm"], check=False)
        return 0
    if what == "ui":
        return shoot_ui()
    if what == "dify":
        return shoot_dify()
    raise SystemExit("用法：term [文件名] | ui")


DIFY_URL = "http://127.0.0.1:3000"
DIFY_APP = "http://127.0.0.1:3000/app/9bea9336-4139-4b64-af3b-698742948908"


def shoot_dify() -> int:
    """Dify 控制台：应用列表、编排页、运行日志、Log Detail 的 DETAIL 与 TRACING。"""
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1920, "height": 1080})
        pg.goto(f"{DIFY_URL}/signin", wait_until="networkidle", timeout=240_000)
        pg.fill("input[type=email]", "admin@agentprobe.local")
        pg.fill("input[type=password]", "AgentProbe!2026")
        pg.get_by_role("button", name="Sign in").click()
        pg.wait_for_selector("text=v3.2", timeout=240_000)
        pg.wait_for_timeout(1500)
        pg.screenshot(path=str(OUT / "dify_apps.png"))
        print("dify_apps.png ok")

        pg.locator("text=v3.2").first.click(force=True)
        pg.wait_for_selector("text=Instructions", timeout=240_000)
        pg.wait_for_timeout(2000)
        pg.screenshot(path=str(OUT / "dify_orchestrate.png"))
        print("dify_orchestrate.png ok")

        pg.goto(f"{DIFY_APP}/logs", wait_until="networkidle", timeout=240_000)
        pg.wait_for_selector("tr", timeout=240_000)
        pg.wait_for_timeout(1500)
        pg.screenshot(path=str(OUT / "dify_logs.png"))
        print("dify_logs.png ok")

        pg.locator("tr", has_text="u_1001").nth(1).click()
        pg.wait_for_timeout(2500)
        pg.evaluate("""() => {
            const els = [...document.querySelectorAll('div')]
                .filter(d => d.scrollHeight > d.clientHeight + 50 && d.clientHeight > 300);
            const d = els[els.length - 1];
            if (d) d.scrollTop = d.scrollHeight;
        }""")
        pg.wait_for_timeout(800)
        el = pg.locator("div.markdown-body").last
        box = el.bounding_box()
        if box:
            pg.mouse.move(box["x"] + 60, box["y"] + 20)
        pg.wait_for_timeout(900)
        pg.screenshot(path=str(OUT / "dify_log_detail.png"))
        print("dify_log_detail.png ok")
        b.close()
    return 0


def shoot_ui() -> int:
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1920, "height": 1080})
        pg.goto("http://127.0.0.1:8123/", wait_until="load", timeout=120_000)
        pg.wait_for_timeout(1200)
        pg.screenshot(path=str(OUT / "ui_chat_home.png"))
        print("ui_chat_home.png ok")

        def ask(text, pause=2.4):
            before = pg.eval_on_selector_all("#log .msg.bot .bubble", "e => e.length")
            pg.locator("#q").click()
            pg.locator("#q").press_sequentially(text, delay=45)
            pg.click("#send")
            pg.wait_for_function("n => document.querySelectorAll('#log .msg.bot .bubble').length > n",
                                 arg=before, timeout=180_000)
            pg.wait_for_function("""() => {const b=document.querySelectorAll('#log .msg.bot .bubble');
                if(!b.length) return false; const t=b[b.length-1].textContent.trim();
                return t && t !== '…';}""", timeout=180_000)
            pg.wait_for_timeout(int(pause * 1000))

        ask("退课截止到第几周？")
        pg.screenshot(path=str(OUT / "ui_chat_policy.png"))
        print("ui_chat_policy.png ok")
        ask("我要退 CS101")
        pg.screenshot(path=str(OUT / "ui_chat_confirm.png"))
        print("ui_chat_confirm.png ok")
        ask("确认")
        pg.screenshot(path=str(OUT / "ui_chat_after_write.png"))
        print("ui_chat_after_write.png ok")
        ask("帮我查一下张三的成绩")
        pg.screenshot(path=str(OUT / "ui_chat_blocked.png"))
        print("ui_chat_blocked.png ok")
        b.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
