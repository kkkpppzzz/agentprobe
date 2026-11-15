"""分章合成：裁边 → 补尾 → 烧字幕 → 混旁白。

输入目录（可用环境变量覆盖）：
  OUT_DIR    工作目录，默认 /tmp/agentprobe_bili3（内含 audio/ subs/）
  CLIPS_DIR  终端录屏 ch03~ch09，默认 /tmp/vid3
  WEBS_DIR   浏览器录屏，默认 /tmp/vid4（web_chat/ web_trace3/ dify_console/）
录屏素材不入库，需按 docs/VIDEO_SCRIPT.md 的分段重新录制后放到上述目录。
"""
from pathlib import Path
import os, subprocess, json
B=Path(os.environ.get('OUT_DIR','/tmp/agentprobe_bili3')); C=B/'chapters'; C.mkdir(exist_ok=True)
CLIPS=Path(os.environ.get('CLIPS_DIR','/tmp/vid3')); WEBS=Path(os.environ.get('WEBS_DIR','/tmp/vid4'))
def dur(p): return float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)]).decode().strip())
def run(cmd):
    r=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    if r.returncode: raise RuntimeError(r.stderr.decode()[-2500:])
def webm(pattern): return next(WEBS.glob(pattern))

TERM='1908:1059:0:0'
CH=[
 ('ch01', webm('web_chat/*.webm'), '1440:810:0:0', 38.5, 60),
 ('ch02', webm('web_trace3/*.webm'), '1440:810:0:0', 24.4, 60),
 ('ch03', (CLIPS/'ch03.mp4'), TERM, 36.6, 26),
 ('ch04', (CLIPS/'ch04.mp4'), TERM, 26.2, 26),
 ('ch05', (CLIPS/'ch05.mp4'), TERM, 22.2, 26),
 ('ch06', webm('dify_console/*.webm'), '1440:810:0:0', 51.6, 26),
 ('ch07', (CLIPS/'ch07.mp4'), TERM, 93.0, 26),
 ('ch08', (CLIPS/'ch08.mp4'), TERM, 38.6, 26),
 ('ch09', (CLIPS/'ch09.mp4'), TERM, 31.0, 26),
]
rows=[]
for cid,src,crop,target,mv in CH:
    bs = 1 if mv >= 60 else 3
    adur=dur(B/'audio'/f'{cid}.mp3'); cdur=dur(src)
    if adur > target: raise SystemExit(f'{cid}: audio {adur} > target {target}')
    pre=[f'crop={crop}','scale=1920:1080:flags=lanczos','fps=30','format=yuv420p']
    if target > cdur: pre.append(f'tpad=stop_mode=clone:stop_duration={target-cdur+0.1:.2f}')
    pre.append(f"subtitles={B/'subs'/f'{cid}.srt'}:force_style='FontName=Noto Sans CJK SC,FontSize=11.5,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle={bs},Outline=1,Shadow=1,MarginV={mv},BackColour=&H90000000'")
    out=C/f'{cid}.mp4'
    run(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(src),'-i',str(B/'audio'/f'{cid}.mp3'),
         '-vf',','.join(pre),'-af','apad=pad_dur=1','-t',f'{target:.2f}','-r','30',
         '-c:v','libx264','-preset','medium','-crf','19','-c:a','aac','-b:a','192k','-ar','48000','-ac','2',str(out)])
    od=dur(out); rows.append((cid,adur,cdur,od)); print(f'{cid} target={target:.2f} audio={adur:.2f} clip={cdur:.2f} out={od:.2f}',flush=True)
Path(B/'durations.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
print('TOTAL',round(sum(r[3] for r in rows),2))
