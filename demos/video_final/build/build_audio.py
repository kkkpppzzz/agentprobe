import subprocess, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from narration import CUES

B = Path('/tmp/agentprobe_bili3')
TTS, AU, SU = B/'tts', B/'audio', B/'subs'
for d in (TTS, AU, SU): d.mkdir(exist_ok=True)
VOICE = 'zh-CN-XiaoxiaoNeural'
RATE = '+2%'

def dur(p):
    return float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)]).decode().strip())

def synth(text, out):
    if out.exists() and out.stat().st_size > 1000: return
    subprocess.run([sys.executable,'-m','edge_tts','--voice',VOICE,'--rate='+RATE,
                    '--text',text,'--write-media',str(out)],
                   check=True, stdout=subprocess.DEVNULL)

def fmt(t):
    ms=int(round(t*1000)); h=ms//3600000; ms%=3600000; m=ms//60000; ms%=60000; s=ms//1000; ms%=1000
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'

meta={}
for cid, cues in CUES.items():
    files=[]; spans=[]; t=0.0
    for i,(start,text) in enumerate(cues,1):
        mp3=TTS/f'{cid}_{i:02d}.mp3'
        synth(text, mp3)
        d=dur(mp3)
        st=max(start, t+0.12)
        spans.append((st, st+d, text))
        files.append((str(mp3), st))
        t=st+d
    total=t+0.35
    cmd=['ffmpeg','-hide_banner','-loglevel','error','-y']
    for f,_ in files: cmd += ['-i', f]
    parts=[]
    for idx,(f,st) in enumerate(files):
        parts.append(f'[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,'
                     f'adelay={int(round(st*1000))}|{int(round(st*1000))}[a{idx}]')
    mix=''.join(f'[a{idx}]' for idx in range(len(files)))
    fc=';'.join(parts)+f';{mix}amix=inputs={len(files)}:duration=longest:normalize=0,apad=whole_dur={total:.3f}[out]'
    cmd += ['-filter_complex', fc, '-map','[out]','-t',f'{total:.3f}','-c:a','libmp3lame','-b:a','192k', str(AU/f'{cid}.mp3')]
    subprocess.run(cmd, check=True)
    srt=[]
    for i,(st,en,txt) in enumerate(spans,1):
        srt.append(f'{i}\n{fmt(st)} --> {fmt(en)}\n{txt}\n')
    (SU/f'{cid}.srt').write_text('\n'.join(srt), encoding='utf-8')
    meta[cid]={'audio':round(dur(AU/f'{cid}.mp3'),3),'cues':len(spans),
               'last_end':round(spans[-1][1],2)}
    print(cid, meta[cid], flush=True)
(B/'audio_meta.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
