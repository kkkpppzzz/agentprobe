"""拼接分章 + 生成全片 SRT 与章节时间轴。工作目录用 OUT_DIR 覆盖，默认 /tmp/agentprobe_bili3。"""
from pathlib import Path
import os, subprocess, re, json
B=Path(os.environ.get('OUT_DIR','/tmp/agentprobe_bili3')); C=B/'chapters'; SUB=B/'subs'
order=[f'ch{i:02d}' for i in range(1,10)]
titles=['真实操作：退课、确认与引用','失败轨迹：只有两次调用','一条命令跑三层质量','TOOL-03 失败归因','失败聚类','本地 Dify Workflow 节点级 trace','12 条 Workflow 现场实跑','AI 生成与人工校准','外部验证与边界']
def dur(p): return float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)]).decode().strip())
lst=B/'list.txt'; lst.write_text(''.join(f"file '{C}/{c}.mp4'\n" for c in order),encoding='utf-8')
out=B/'AgentProbe_B站实操版.mp4'
r=subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(lst),'-c','copy','-movflags','+faststart',str(out)],stderr=subprocess.PIPE)
if r.returncode: raise SystemExit(r.stderr.decode()[-2000:])
print('final',dur(out),out.stat().st_size)
def parse(text):
    cues=[]
    for b in re.split(r'\n\s*\n',text.strip()):
        lines=b.splitlines()
        if len(lines)<2: continue
        m=re.match(r'(\d+):(\d+):(\d+),(\d+) --> (\d+):(\d+):(\d+),(\d+)',lines[1])
        if not m: continue
        h1,m1,s1,ms1,h2,m2,s2,ms2=map(int,m.groups())
        cues.append((h1*3600+m1*60+s1+ms1/1000,h2*3600+m2*60+s2+ms2/1000,'\n'.join(lines[2:])))
    return cues
def fmt(t):
    ms=int(round(t*1000)); h=ms//3600000; ms%=3600000; m=ms//60000; ms%=60000; s=ms//1000; ms%=1000
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'
allc=[]; off=0.0; starts=[]
for c,t in zip(order,titles):
    d=dur(C/f'{c}.mp4'); starts.append((off,t))
    for st,en,txt in parse((SUB/f'{c}.srt').read_text()):
        allc.append((st+off,en+off,txt))
    off+=d
srt=[]
for i,(st,en,txt) in enumerate(allc,1): srt.append(f'{i}\n{fmt(st)} --> {fmt(en)}\n{txt}\n')
(B/'AgentProbe_B站实操版.srt').write_text('\n'.join(srt),encoding='utf-8')
lines=[]
for t,title in starts:
    mm=int(t//60); ss=int(t%60); lines.append(f'{mm:02d}:{ss:02d} {title}')
(B/'chapter_timestamps.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print('\n'.join(lines))
