"""강의 전사·편집·내보내기. 모든 시각은 원본 파일 시작을 기준으로 한 초 단위.

명령
  check       필요한 프로그램·모듈·그래픽카드·PDF용 브라우저 점검
  transcribe  영상(또는 음성) 받아쓰기. 10분 조각 + 30초 겹침, 중단 후 이어하기
  edit        편집표(JSON)대로 복습본 영상·전사 만들기
  mask        받아쓴 글의 수강생 이름을 '수강생 A'처럼 가리기
  export      복습본 폴더의 md 파일을 HTML·PDF로 내보내기
"""
import argparse
import html
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

CHUNK = 600            # 받아쓰기 조각 길이(초)
OVERLAP = 30           # 조각끼리 겹치는 길이(초). 경계에서 문장이 잘리지 않게 함
DEFAULT_MODEL = "large-v3-turbo"
MODEL_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
VIDEO_EXT = ".mp4"
AUDIO_EXT = ".m4a"
WIN = os.name == "nt"


# ───────────────────────── 공통 도구 ─────────────────────────

def dump(file, value):
    file.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def read(file):
    return json.loads(Path(file).read_text(encoding="utf-8-sig"))


def need_ffmpeg():
    missing = [x for x in ("ffmpeg", "ffprobe") if not shutil.which(x)]
    if missing:
        raise SystemExit(f"{', '.join(missing)}을(를) 찾을 수 없어요. 먼저 `check` 명령으로 설치 상태를 확인하세요.")


def probe(file):
    return json.loads(sp.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(file)]))


def ff(*args, capture=False):
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-n", *map(str, args)]
    return sp.run(cmd, check=True, stdout=sp.PIPE if capture else None).stdout


def stamp(s):
    n = int(s + 0.5)
    return f"{n//3600:02}:{n//60%60:02}:{n%60:02}"


def human(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec}초"
    h, m = sec // 3600, sec // 60 % 60
    return f"{h}시간 {m}분" if h else f"{m}분"


def streams(info, kind):
    return [s for s in info["streams"] if s.get("codec_type") == kind and s.get("disposition", {}).get("attached_pic", 0) == 0]


def media_duration(info):
    for value in [info.get("format", {}).get("duration")] + [s.get("duration") for s in info["streams"]]:
        try:
            if value and float(value) > 0:
                return float(value)
        except ValueError:
            pass
    raise SystemExit("파일 길이를 읽을 수 없어요. 파일이 손상되지 않았는지 확인하세요.")


def frame_rate(vs):
    """줌 녹화처럼 화면 속도가 들쭉날쭉하거나 정보가 빈 파일도 안전하게 처리한다."""
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            rate = Fraction(vs.get(key) or "0/0")
            if 1 <= rate <= 120:
                return rate.limit_denominator(1001)
        except (ValueError, ZeroDivisionError):
            pass
    return Fraction(30)


def transcript(file, rows, chapters):
    events = [(t, 1, f"[{stamp(t)}] {x}") for t, x in rows]
    events += [(t, 0, f"━━ {stamp(t)}  {x} ━━") for t, x in chapters]
    lines = ["목차", *[f"{stamp(t)}  {x}" for t, x in chapters], "전사"] if chapters else ["전사"]
    lines.extend(x for _, _, x in sorted(events))
    file.write_text("\n\n".join(lines) + "\n", encoding="utf-8-sig")


def has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# ───────────────────────── 그래픽카드 ─────────────────────────

def setup_cuda_dlls():
    """윈도우에서 pip로 설치한 NVIDIA 라이브러리를 찾을 수 있게 한다."""
    if not WIN:
        return
    import sysconfig
    for folder in ["nvidia/cublas/bin", "nvidia/cudnn/bin", "ctranslate2"]:
        dll = Path(sysconfig.get_path("platlib")) / folder
        if dll.exists():
            os.add_dll_directory(str(dll))
            os.environ["PATH"] = str(dll) + os.pathsep + os.environ["PATH"]


def cuda_count():
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count()
    except Exception:
        return 0


def pick_device(requested):
    if requested != "auto":
        return requested
    return "cuda" if cuda_count() > 0 else "cpu"


def load_model(name, device):
    from faster_whisper import WhisperModel, BatchedInferencePipeline
    model = WhisperModel(name, device=device, compute_type="float16" if device == "cuda" else "int8")
    return BatchedInferencePipeline(model)


def model_cached(name):
    if Path(name).is_dir():
        return True
    if name not in (DEFAULT_MODEL, "turbo"):
        return None
    base = Path(os.environ.get("HF_HUB_CACHE") or Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface") / "hub")
    snaps = base / f"models--{MODEL_REPO.replace('/', '--')}" / "snapshots"
    return any((p / "model.bin").is_file() for p in snaps.glob("*")) if snaps.exists() else False


# ───────────────────────── PDF용 브라우저 ─────────────────────────

def find_browser(custom=None):
    if custom:
        return str(custom) if Path(custom).exists() or shutil.which(str(custom)) else None
    cands = []
    if WIN:
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            root = os.environ.get(env)
            if root:
                cands += [Path(root) / "Microsoft/Edge/Application/msedge.exe",
                          Path(root) / "Google/Chrome/Application/chrome.exe"]
    elif sys.platform == "darwin":
        cands += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                  Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                  Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    for c in cands:
        if c.exists():
            return str(c)
    for name in ("msedge", "microsoft-edge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    return None


# ───────────────────────── check ─────────────────────────

def check(args):
    ok = True
    mac = sys.platform == "darwin"

    def line(good, label, hint=""):
        print(f"{'✓' if good else '✗'} {label}" + ("" if good or not hint else f"\n    → {hint}"))

    py_ok = sys.version_info >= (3, 9)
    ok &= py_ok
    line(py_ok, f"Python {sys.version.split()[0]}", "Python 3.9 이상을 설치하세요 (python.org).")

    ff_hint = "윈도우: winget install Gyan.FFmpeg  /  맥: brew install ffmpeg  (설치 후 터미널을 다시 여세요)"
    for tool in ("ffmpeg", "ffprobe"):
        good = bool(shutil.which(tool))
        ok &= good
        line(good, tool, ff_hint)

    req = Path(__file__).resolve().parent.parent / "requirements.txt"
    pip = f"{'python' if WIN else 'python3'} -m pip install -r \"{req}\""
    for mod, label in [("numpy", "numpy"), ("scipy", "scipy"), ("faster_whisper", "faster-whisper (받아쓰기)"), ("markdown", "markdown (HTML 내보내기)")]:
        good = has_module(mod)
        ok &= good
        line(good, label, pip)

    gpus = cuda_count() if has_module("ctranslate2") else 0
    if gpus:
        line(True, f"NVIDIA 그래픽카드 {gpus}개: 빠른 받아쓰기 가능")
        if WIN and not (has_module("nvidia.cublas") and has_module("nvidia.cudnn")):
            print("    → 그래픽카드 오류가 나면: python -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12")
    else:
        print("• 그래픽카드(NVIDIA) 없음: CPU로 받아써요. 영상 1시간에 수십 분 걸릴 수 있어요"
              + (" (맥은 항상 CPU)." if mac else "."))

    name = str(args.model or DEFAULT_MODEL)
    cached = model_cached(name)
    if cached:
        line(True, f"받아쓰기 모델 {name} 준비됨")
    elif cached is False:
        print(f"• 받아쓰기 모델 {name}: 처음 실행할 때 자동으로 내려받아요 (약 1.6GB, 인터넷 필요).")

    browser = find_browser(args.browser)
    line(bool(browser), f"PDF용 브라우저: {browser or '없음'}",
         "Edge나 크롬을 설치하면 PDF도 만들어요. 없어도 HTML은 만들어져요.")

    print("\n준비 완료" if ok else "\n✗ 표시된 것을 설치한 뒤 다시 check 하세요.")
    sys.exit(0 if ok else 1)


# ───────────────────────── transcribe ─────────────────────────

def merge_rows(work):
    """겹쳐 받아쓴 조각들을 이어 붙인다. 이미 앞 조각에서 나온 말은 단어 단위로 걸러 낸다."""
    meta = read(work / "source.json")
    chunk = meta.get("chunk", CHUNK)
    parts = sorted(work.glob("[0-9]*.json"))
    rows, prev_end = [], -1.0
    for i, part in enumerate(parts):
        t = int(part.stem)
        last = i == len(parts) - 1
        for seg in read(part):
            if not last and seg["start"] >= t + chunk:
                continue                       # 다음 조각이 맡는 부분
            words = seg.get("words") or []
            end = words[-1][1] if words else seg["end"]
            if end <= prev_end + 0.05:
                continue                       # 앞 조각에서 이미 받아쓴 말
            if seg["start"] < prev_end - 0.05:
                if words:
                    words = [w for w in words if (w[0] + w[1]) / 2 >= prev_end]
                    if not words:
                        continue
                    seg = dict(start=words[0][0], end=seg["end"], text="".join(w[2] for w in words).strip(), words=words)
                else:
                    seg = dict(seg, start=prev_end)
            if seg["text"].strip():
                rows.append(seg)
                prev_end = max(prev_end, end)
    return rows


def transcribe(args):
    need_ffmpeg()
    import numpy as np
    setup_cuda_dlls()
    file = args.video.resolve(strict=True)
    info = probe(file)
    if not streams(info, "audio"):
        raise SystemExit("소리 트랙이 없는 파일이에요. 소리가 들어 있는 영상이나 음성 파일을 지정하세요.")
    has_video = bool(streams(info, "video"))
    duration = media_duration(info)
    name = str(args.model.resolve() if args.model and Path(args.model).exists() else (args.model or DEFAULT_MODEL))
    identity = dict(source=str(file), size=file.stat().st_size, modified=file.stat().st_mtime_ns,
                    duration=duration, video=has_video, model=name, language=args.language,
                    chunk=args.chunk, overlap=OVERLAP)
    args.project.mkdir(parents=True, exist_ok=True)
    work = args.project / ".lecture-review"
    if not work.exists():
        if any(args.project.iterdir()):
            raise SystemExit("결과 폴더가 비어 있지 않아요. 새 폴더를 지정하세요.")
        work.mkdir()
        dump(work / "source.json", identity)
    old = read(work / "source.json")
    if {k: v for k, v in old.items() if k != "model"} != {k: v for k, v in identity.items() if k != "model"}:
        raise SystemExit("이 결과 폴더는 다른 파일(또는 이전 버전 설정)로 만든 작업이에요. 새 결과 폴더를 지정하세요.")
    if old["model"] != name:
        raise SystemExit(f"이어하기는 처음과 같은 모델이어야 해요: --model \"{old['model']}\"")

    device = pick_device(args.device)
    starts = list(range(0, math.ceil(duration), args.chunk))
    todo = [t for t in starts if not (work / f"{t:08}.json").exists()]
    print(f"영상 길이 {human(duration)}, 조각 {len(starts)}개 중 {len(todo)}개 남음. "
          f"장치: {'그래픽카드(GPU)' if device == 'cuda' else 'CPU'}", flush=True)
    if todo and device == "cpu":
        print("CPU는 그래픽카드보다 훨씬 느려요. 첫 조각이 끝나면 실제 속도로 남은 시간을 알려 드려요.", flush=True)
    if todo and model_cached(name) is False:
        print(f"받아쓰기 모델 {name}을(를) 내려받는 중이에요 (처음 한 번, 약 1.6GB)…", flush=True)

    model = load_model(name, device) if todo else None
    started, done_sec = time.time(), 0.0
    for t in todo:
        part = work / f"{t:08}.json"
        length = min(args.chunk + OVERLAP, duration - t)
        buf = ff("-ss", t, "-i", file, "-t", length, "-map", "0:a:0", "-ar", 16000, "-ac", 1, "-f", "s16le", "-", capture=True)
        audio = np.frombuffer(buf, "<i2").astype("float32") / 32768

        def run(m):
            out = []
            if len(audio):
                segments, _ = m.transcribe(audio, language=args.language, batch_size=8, vad_filter=True, word_timestamps=True)
                for seg in segments:
                    out.append(dict(start=t + seg.start, end=t + seg.end, text=seg.text.strip(),
                                    words=[[t + w.start, t + w.end, w.word] for w in seg.words or []]))
            return out

        try:
            local = run(model)
        except (RuntimeError, OSError) as e:
            if device != "cuda":
                raise
            print(f"그래픽카드 사용 중 오류가 나서 CPU로 바꿔 계속해요. ({str(e)[:120]})", flush=True)
            device = "cpu"
            model = load_model(name, device)
            local = run(model)
        tmp = part.with_suffix(".tmp")
        dump(tmp, local)
        tmp.replace(part)
        done_sec += min(args.chunk, duration - t)
        left = sum(min(args.chunk, duration - x) for x in todo if x > t)
        speed = done_sec / max(1e-6, time.time() - started)
        eta = f", 남은 시간 약 {human(left / speed)}" if left else ""
        print(f"{stamp(min(t + args.chunk, duration))} / {stamp(duration)} 완료{eta}", flush=True)

    merged = work / "transcript.json"
    if not merged.exists():
        dump(merged, merge_rows(work))
    target = args.project / "원본 전사.txt"
    if not target.exists():
        transcript(target, [(r["start"], r["text"]) for r in read(merged)], [])
    print(f"받아쓰기 완료: {target}")


# ───────────────────────── edit ─────────────────────────

def timeline(duration, fps, cuts):
    keep = []
    last = pos = 0
    for c in sorted(cuts, key=lambda c: c["start"]):
        a, b = c["start"], c["end"]
        if not (0 <= a < b <= duration) or not str(c.get("reason", "")).strip():
            raise SystemExit(f"제외 구간 오류(시각 범위나 이유를 확인하세요): {c}")
        a, b = round(a * fps) / fps, duration if b == duration else min(duration, round(b * fps) / fps)
        if a > last:
            keep.append((last, a, pos))
            pos += a - last
        last = max(last, b)
    if last < duration:
        keep.append((last, duration, pos))
    if not keep:
        raise SystemExit("남는 구간이 없어요.")
    return keep


def map_time(t, keep):
    for i, (a, b, p) in enumerate(keep):
        if a <= t < b or (i == len(keep) - 1 and t == b):
            return p + t - a
    return None


def render(file, dest, keep, rate, scratch, has_video):
    names = []
    for i, (a, b, p) in enumerate(keep):
        name = f"part{i:04}.mkv"
        print(f"편집 {i + 1}/{len(keep)} 구간 만드는 중…", flush=True)
        # 같은 화면 속도로 맞추고 무손실 소리(FLAC)로 이어 붙여야 이음새 소리 밀림이 없다.
        if has_video:
            ff("-ss", f"{a:.9f}", "-i", file, "-t", f"{b - a:.9f}", "-map", "0:v:0", "-map", "0:a:0",
               "-vf", f"fps={rate},pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-crf", 18, "-preset", "veryfast",
               "-pix_fmt", "yuv420p", "-c:a", "flac", "-ar", 48000, scratch / name)
        else:
            ff("-ss", f"{a:.9f}", "-i", file, "-t", f"{b - a:.9f}", "-map", "0:a:0", "-c:a", "flac", "-ar", 48000, scratch / name)
        names.extend([f"file '{name}'", f"duration {b - a:.9f}"])
    listing = scratch / "parts.txt"
    listing.write_text("\n".join(names) + "\n", encoding="ascii")
    print("구간 이어 붙이는 중…", flush=True)
    maps = ["-map", "0:v:0", "-c:v", "copy"] if has_video else []
    ff("-f", "concat", "-safe", 1, "-i", listing, *maps, "-map", "0:a:0",
       "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dest)
    for f in scratch.glob("part*.mkv"):
        f.unlink()


def verify(file, dest, keep, fps):
    """이음새 소리를 원본과 대조한다. 실패해도 멈추지 않고 '확인 필요'로 기록만 한다."""
    import numpy as np
    from scipy.signal import correlate
    checks = []
    expected = sum(b - a for a, b, _ in keep)
    info = probe(dest)
    for s in info["streams"]:
        if s.get("codec_type") in ("video", "audio"):
            got = float(s.get("duration") or media_duration(info))
            if abs(got - expected) > max(.12, 2 / fps):
                checks.append([0, f"확인 필요: {s['codec_type']} 길이 {got:.2f}초, 예상 {expected:.2f}초"])

    def sample(f, t, n):
        return np.frombuffer(ff("-ss", f"{t:.8f}", "-i", f, "-t", f"{n:.8f}", "-map", "0:a:0", "-ar", 8000, "-ac", 1,
                                "-f", "f32le", "-", capture=True), "<f4")

    for a, b, p in keep:
        for offset in sorted({min(1, (b - a) / 3), max(.15, b - a - 1.3)}):
            n = min(.8, b - a - offset - .15)
            if n < .15:
                checks.append([p, "구간이 짧아 직접 확인"]); continue
            lead = min(.12, p + offset)
            x = sample(file, a + offset, n); y = sample(dest, p + offset - lead, n + lead + .12)
            if len(x) == 0 or len(y) < len(x) or np.max(abs(x)) < .003:
                checks.append([p + offset, "무음 또는 짧은 신호: 화면 확인"]); continue
            score = correlate(y, x, mode="valid", method="fft") / (np.linalg.norm(x) * np.sqrt(np.maximum(
                1e-12, np.convolve(y.astype(float) ** 2, np.ones(len(x)), mode="valid"))))
            # 반복되는 소리는 비슷한 위치가 여럿 맞을 수 있어 0 근처만 본다.
            center = int(round(lead * 8000))
            near = score[max(0, center - 240):center + 241]
            best = float(max(near)) if len(near) else 0.0
            checks.append([p + offset, "음성 대조 통과" if best >= .85 else f"확인 필요: 소리 대조 점수 낮음 ({best:.2f})"])
    return checks


def next_free(folder, base):
    target, n = folder / base, 2
    while target.exists():
        target, n = folder / f"{base} {n}", n + 1
    return target


def edit(args):
    need_ffmpeg()
    folder = args.project
    work = folder / ".lecture-review"
    meta = read(work / "source.json")
    file = Path(meta["source"])
    if not file.exists():
        raise SystemExit(f"원본 파일을 찾을 수 없어요: {file}")
    if (file.stat().st_size, file.stat().st_mtime_ns) != (meta["size"], meta["modified"]):
        raise SystemExit("받아쓰기 이후 원본 파일이 바뀌었어요. 새 결과 폴더에서 다시 받아쓰세요.")
    info = probe(file)
    has_video = meta.get("video", bool(streams(info, "video")))
    rate = frame_rate(streams(info, "video")[0]) if has_video else Fraction(1000)
    fps = float(rate)
    plan = read(args.plan)
    plan.setdefault("cuts", []); plan.setdefault("chapters", [])
    duration = meta["duration"]
    keep = timeline(duration, fps, plan["cuts"])
    chapters = []
    for c in plan["chapters"]:
        t = map_time(c["time"], keep)
        if t is None:
            raise SystemExit(f"제외 구간 안에 있는 목차예요. 시각을 고치세요: {c}")
        chapters.append((round(t, 3), c["title"]))
    chapters.sort()

    rows = read(work / "transcript.json") if (work / "transcript.json").exists() else merge_rows(work)
    data = []
    for r in rows:
        for a, b, p in keep:
            if r["end"] <= a or r["start"] >= b:
                continue
            if r["start"] >= a and r["end"] <= b:
                data.append((p + r["start"] - a, r["text"])); continue
            words = [w for w in r.get("words") or [] if a <= (w[0] + w[1]) / 2 < b]
            if words:
                data.append((p + max(0, words[0][0] - a), "".join(w[2] for w in words).strip()))
            elif not r.get("words") and a <= (r["start"] + r["end"]) / 2 < b:
                data.append((p + max(0, r["start"] - a), r["text"]))

    target = next_free(folder, "복습본")
    free = shutil.disk_usage(folder).free
    if plan["cuts"] and free < file.stat().st_size * 2:
        print(f"주의: 남은 디스크 공간({free / 2**30:.1f}GB)이 원본의 두 배보다 적어요. 중간에 실패할 수 있어요.", flush=True)
    ext = VIDEO_EXT if has_video else AUDIO_EXT
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        scratch = Path(tmp)
        result = scratch / "결과"; result.mkdir()
        media = result / f"강의 복습{ext}"
        checks = []
        if plan["cuts"]:
            render(file, media, keep, rate, scratch, has_video)
            try:
                checks = verify(file, media, keep, fps if has_video else 25)
            except Exception as e:      # 대조가 실패해도 만든 영상은 남긴다
                checks = [[0, f"확인 필요: 자동 대조를 끝내지 못했어요 ({e})"]]
        transcript(result / "복습본 전사.txt", data, chapters)
        kept_total = sum(b - a for a, b, _ in keep)
        cutlist = ["| 원본 시작 | 원본 종료 | 복습본 이음새 | 제외 이유 |", "|---|---|---|---|"]
        for c in sorted(plan["cuts"], key=lambda c: c["start"]):
            seam = next((p for a, b, p in keep if a >= c["end"] - 1e-6), kept_total)
            cutlist.append(f"| 원본 {stamp(c['start'])} | 원본 {stamp(c['end'])} | {stamp(seam)} | {c['reason']} |")
        if not plan["cuts"]:
            cutlist.append(f"\n제외 구간 없음. 복습 영상은 원본 {file.name}입니다.")
        (result / "제외 구간.md").write_text("\n".join(cutlist) + "\n", encoding="utf-8")
        dump(result / "편집 기록.json", dict(source=str(file), media=media.name if plan["cuts"] else None,
                                         keep=keep, chapters=chapters, audio_checks=checks))
        result.rename(target)
    warn = [c for c in checks if c[1].startswith("확인 필요")]
    kept = sum(b - a for a, b, _ in keep)
    print(f"복습본 완성: {target}  (원본 {stamp(duration)} → 복습본 {stamp(kept)})")
    for t, msg in warn:
        print(f"  ⚠ 편집본 {stamp(t)}: {msg}")
    if warn:
        print("  ⚠ 위 지점은 직접 재생해서 확인하세요. 결과 파일은 그대로 남겨 두었어요.")


# ───────────────────────── mask (수강생 이름 가리기) ─────────────────────────

NAME_HINT = re.compile(r"([가-힣]{2,4})\s?(님|씨|선생님|학생|수강생|대표님|작가님)(?=$|[^가-힣]|[이가은는을를의께도와과에랑한])")
NOT_NAME = {"여러", "여러분", "강사", "선생", "대표", "작가", "회원", "수강", "학생", "고객", "사장", "팀장", "부장",
            "저희", "우리", "모든", "그분", "이분", "저분", "어떤", "다른", "많은", "새로운", "처음", "오늘", "질문",
            "구독", "시청", "참여", "고객분", "분들", "한분", "두분", "손님", "형님", "언니", "누나", "오빠"}


def mask_text(text, pairs):
    for real, alias in pairs:
        text = text.replace(real, alias)
    return text


def mask_words(words, pairs):
    """단어 조각으로 나뉜 이름도 가린다. 시각은 그대로 두고 글자만 바꾼다."""
    joined, spans = "", []
    for w in words:
        spans.append((len(joined), len(joined) + len(w[2])))
        joined += w[2]
    for real, alias in pairs:
        start = joined.find(real)
        while start >= 0:
            end = start + len(real)
            hit = [i for i, (a, b) in enumerate(spans) if a < end and b > start]
            for k, i in enumerate(hit):
                a, b = spans[i]
                text = words[i][2]
                head = text[:max(0, start - a)] if k == 0 else ""
                tail = text[end - a:] if i == hit[-1] and end < b else ""
                words[i][2] = head + (alias if k == 0 else "") + tail
            joined, spans = "", []
            for w in words:
                spans.append((len(joined), len(joined) + len(w[2])))
                joined += w[2]
            start = joined.find(real, start + len(alias))
    return words


def mask_targets(folder):
    files = [f for f in folder.rglob("*") if f.is_file() and f.suffix in (".md", ".txt")
             and ".lecture-review" not in f.parts and "templates" not in f.parts]
    files += [f for f in folder.rglob("편집 기록.json")]
    return files


def name_candidates(folder, aliases):
    found = {}
    texts = [f.read_text(encoding="utf-8-sig") for f in mask_targets(folder)]
    tj = folder / ".lecture-review" / "transcript.json"
    if tj.exists():
        texts.append("\n".join(r["text"] for r in read(tj)))
    for text in texts:
        for line in text.splitlines():
            for m in NAME_HINT.finditer(line):
                word = m[1]
                if word in NOT_NAME or any(word in a for a in aliases):
                    continue
                found.setdefault(m[0], [0, line.strip()[:80]])[0] += 1
    return found


def mask(args):
    folder = args.project.resolve(strict=True)
    work = folder / ".lecture-review"
    aliases = []
    if args.names:
        raw = read(args.names)
        if isinstance(raw, list):
            raw = {n: f"수강생 {chr(65 + i)}" if i < 26 else f"수강생 {i + 1}" for i, n in enumerate(raw)}
        pairs = sorted(((k.strip(), v.strip()) for k, v in raw.items() if k.strip()), key=lambda x: -len(x[0]))
        aliases = [v for _, v in pairs]
        changed = 0
        tj = work / "transcript.json"
        if tj.exists():
            rows = read(tj)
            for r in rows:
                new = mask_text(r["text"], pairs)
                if new != r["text"] or any(real in "".join(w[2] for w in r.get("words") or []) for real, _ in pairs):
                    r["text"] = new
                    r["words"] = mask_words(r.get("words") or [], pairs)
                    changed += 1
            dump(tj, rows)
        for f in mask_targets(folder):
            text = f.read_text(encoding="utf-8-sig")
            new = mask_text(text, pairs)
            if new != text:
                f.write_text(new, encoding="utf-8-sig" if f.suffix == ".txt" else "utf-8")
                changed += 1
        if work.exists():
            dump(work / "names.json", dict(pairs))     # 이 PC에만 남는 대응표. 공유하지 말 것
        print(f"이름 {len(pairs)}개를 가렸어요 (바뀐 곳 {changed}곳). 대응표는 .lecture-review/names.json 에만 있어요.")
        print("이미 만든 HTML·PDF가 있으면 export를 다시 실행하세요.")
    left = name_candidates(folder, aliases)
    if left:
        print("\n남은 이름 후보예요. 사람 이름이면 names.json에 넣고 다시 실행하세요 (기계가 다 찾지는 못해요):")
        for word, (n, line) in sorted(left.items(), key=lambda x: -x[1][0]):
            print(f"  {word} ×{n}   예: {line}")
    else:
        print("\n'○○님·○○씨' 꼴로 남은 이름 후보는 없어요. 그래도 결과를 한 번 훑어보세요.")


# ───────────────────────── export ─────────────────────────

STYLE = """
:root{--fg:#1d1d1f;--muted:#6e6e73;--line:#e5e5ea;--accent:#2563eb;--bg:#fff;--soft:#f5f5f7}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.75 "Pretendard","Noto Sans KR","Malgun Gothic","Apple SD Gothic Neo",system-ui,sans-serif;word-break:keep-all}
main{max-width:820px;margin:0 auto;padding:0 20px 80px}
.player{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 0}
.player video,.player audio{display:block;width:100%;max-height:38vh;background:#000;border-radius:8px}
.player audio{background:none}
.player .note{font-size:13px;color:var(--muted);margin:6px 2px 0}
.player .missing{color:#b42318}
h1{font-size:28px;line-height:1.35;margin:28px 0 8px}
h2{font-size:22px;margin:40px 0 12px;padding-top:8px;border-top:1px solid var(--line)}
h3{font-size:18px;margin:28px 0 8px}
blockquote{margin:12px 0;padding:8px 16px;background:var(--soft);border-left:4px solid var(--line);color:var(--muted)}
table{border-collapse:collapse;width:100%;margin:12px 0;font-size:15px}
th,td{border:1px solid var(--line);padding:6px 10px;text-align:left;vertical-align:top}
th{background:var(--soft)}
code{font-family:"D2Coding",Consolas,Menlo,monospace;background:var(--soft);padding:1px 5px;border-radius:4px;font-size:.92em}
pre{background:var(--soft);padding:12px 14px;border-radius:8px;overflow:auto;white-space:pre-wrap}
pre code{background:none;padding:0}
a.ts{color:var(--accent);font-variant-numeric:tabular-nums;text-decoration:none;border-bottom:1px dashed var(--accent);cursor:pointer}
nav.toc{background:var(--soft);border-radius:8px;padding:8px 16px;margin-top:16px;font-size:15px}
nav.toc ul{margin:4px 0;padding-left:18px}
@media print{
  @page{size:A4;margin:16mm 14mm}
  body{font-size:11pt}
  main{max-width:none;padding:0}
  .player,nav.toc{display:none}
  a.ts{color:var(--fg);border:0}
  h2{break-after:avoid}
  pre,table,blockquote{break-inside:avoid}
}
"""

SCRIPT = """
const m=document.getElementById('media');
document.addEventListener('click',e=>{const a=e.target.closest('a.ts');if(!a||!m)return;e.preventDefault();
m.currentTime=+a.dataset.t;m.play().catch(()=>{});m.scrollIntoView({block:'nearest'});});
if(m)m.addEventListener('error',()=>{const n=document.querySelector('.player .note');
n.classList.add('missing');n.textContent='영상 파일을 열 수 없어요. 이 HTML 파일과 같은 폴더에 영상 파일을 두세요: '+m.dataset.name;},true);
"""

TS = re.compile(r"(?<![\d:])(\d{1,2}):([0-5]\d):([0-5]\d)(?![\d:])")
ORIGINAL = re.compile(r"원본\s*:?\s*(\d{1,2}:\d\d:\d\d\s*[~\-–]\s*)?$")   # '원본 00:09:43'은 원본 기준이라 링크로 만들지 않음


def link_times(body):
    """본문의 HH:MM:SS 시각을 누르면 영상이 그 지점으로 가는 링크로 바꾼다(코드·링크 안은 그대로)."""
    out, depth = [], 0
    for piece in re.split(r"(<[^>]+>)", body):
        if piece.startswith("<"):
            tag = re.match(r"</?\s*(\w+)", piece)
            if tag and tag.group(1).lower() in ("a", "code", "pre") and not piece.endswith("/>"):
                depth += -1 if piece.startswith("</") else 1
            out.append(piece)
        elif depth > 0:
            out.append(piece)
        else:
            def link(m):
                if ORIGINAL.search(m.string[:m.start()]):
                    return m[0]
                sec = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
                return f'<a class="ts" href="#t={sec}" data-t="{sec}">{m[0]}</a>'
            out.append(TS.sub(link, piece))
    return "".join(out)


def media_for(folder):
    for ext in (VIDEO_EXT, AUDIO_EXT):
        f = folder / f"강의 복습{ext}"
        if f.exists():
            return f.name, ext == VIDEO_EXT
    log = folder / "편집 기록.json"
    if log.exists():
        src = Path(read(log)["source"])
        is_video = src.suffix.lower() not in (".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus")
        return (src.as_uri() if src.is_absolute() else src.name), is_video
    return None, True


def to_html(md_file, media, is_video):
    import markdown
    text = md_file.read_text(encoding="utf-8-sig")
    conv = markdown.Markdown(extensions=["tables", "fenced_code", "def_list", "footnotes", "sane_lists", "toc"], extension_configs={"toc": {"toc_depth": "2-3"}})
    body = link_times(conv.convert(text))
    title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("# ")), md_file.stem)
    player = ""
    if media:
        tag = "video" if is_video else "audio"
        shown = html.escape(media.rsplit("/", 1)[-1])
        player = (f'<div class="player"><{tag} id="media" controls preload="metadata" src="{html.escape(media)}" '
                  f'data-name="{shown}"></{tag}><p class="note">파란 시각을 누르면 그 지점부터 재생돼요.</p></div>')
    toc = f'<nav class="toc">{conv.toc}</nav>' if getattr(conv, "toc_tokens", None) and len(text) > 3000 else ""
    return (f'<!DOCTYPE html>\n<html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>'
            f'<style>{STYLE}</style></head><body><main>{player}{toc}{body}</main><script>{SCRIPT}</script></body></html>\n')


def to_pdf(browser, html_file, pdf_file):
    with tempfile.TemporaryDirectory() as profile:
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
               f"--user-data-dir={profile}", "--no-pdf-header-footer", "--print-to-pdf-no-header",
               f"--print-to-pdf={pdf_file}", html_file.resolve().as_uri()]
        if not WIN and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(1, "--no-sandbox")
        if pdf_file.exists():
            pdf_file.unlink()
        try:
            sp.run(cmd, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=180)
        except (OSError, sp.TimeoutExpired):
            return False
    return pdf_file.exists() and pdf_file.stat().st_size > 0


def export(args):
    if not has_module("markdown"):
        raise SystemExit("markdown 모듈이 없어요: python -m pip install markdown")
    folder = args.folder.resolve(strict=True)
    files = [folder / f for f in args.files] if args.files else sorted(folder.glob("*.md"))
    if not files:
        raise SystemExit("내보낼 md 파일이 없어요.")
    media, is_video = media_for(folder)
    browser = None if args.no_pdf else find_browser(args.browser)
    if not args.no_pdf and not browser:
        print("Edge나 크롬을 찾지 못해 PDF는 건너뛰어요. HTML은 만들어요.")
    for md in files:
        page = md.with_suffix(".html")
        page.write_text(to_html(md, media, is_video), encoding="utf-8")
        msg = f"✓ {page.name}"
        if browser:
            pdf = md.with_suffix(".pdf")
            msg += f", {pdf.name}" if to_pdf(browser, page, pdf) else "  (PDF 실패: --browser로 브라우저 경로를 지정해 보세요)"
        print(msg)


# ───────────────────────── 실행 ─────────────────────────

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cli = argparse.ArgumentParser(description="강의 전사·편집·내보내기")
    sub = cli.add_subparsers(dest="action", required=True)
    ck = sub.add_parser("check", help="설치 상태 점검")
    ck.add_argument("--model"); ck.add_argument("--browser")
    tr = sub.add_parser("transcribe", help="받아쓰기")
    tr.add_argument("video", type=Path); tr.add_argument("project", type=Path)
    tr.add_argument("--language", default="ko", help="강의 언어 코드 (ko, en, ja …)")
    tr.add_argument("--model", type=Path, help=f"모델 이름 또는 폴더 (기본 {DEFAULT_MODEL})")
    tr.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    tr.add_argument("--chunk", type=int, default=CHUNK, help=argparse.SUPPRESS)
    ed = sub.add_parser("edit", help="편집표대로 복습본 만들기")
    ed.add_argument("project", type=Path); ed.add_argument("plan", type=Path)
    mk = sub.add_parser("mask", help="수강생 이름 가리기 (names.json 없이 실행하면 후보만 보여 줌)")
    mk.add_argument("project", type=Path); mk.add_argument("names", type=Path, nargs="?")
    ex = sub.add_parser("export", help="md를 HTML·PDF로 내보내기")
    ex.add_argument("folder", type=Path); ex.add_argument("files", nargs="*")
    ex.add_argument("--browser"); ex.add_argument("--no-pdf", action="store_true")
    a = cli.parse_args()
    {"check": check, "transcribe": transcribe, "edit": edit, "mask": mask, "export": export}[a.action](a)
