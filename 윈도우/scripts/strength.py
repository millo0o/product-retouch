# 보정 강도 막대 (2026-12-01 망고 요청: 마우스로 왔다갔다하며 원하는 보정 강도 고르기)
#   prep(사진 폴더): 원본을 보정본 위치에 맞춰 겹친 "원본맞춤.jpg(모양은 보정본, 안은 원본 색·빛) / 원본맞춤-web.jpg" + 강도.json(겹침 점수) 만들기
#                    → 화면은 원본맞춤-web 위에 보정본-web 을 투명도로 겹쳐 바로바로 보여 줌 (GPT 안 부름)
#   mix(사진 폴더, 강도): 고른 강도 그대로 보정본·누끼 파일 만들기 (받기 버튼)
#   맥 = bin/strength (Core Image·Vision), 윈도우 = pyvision.strength_* (OpenCV). 표준 라이브러리만 씀.
import glob, json, os, subprocess, sys, threading
import config

BIN = os.path.join(config.ROOT, "bin")
MAC = config.ENGINE == "mac"
WARN_BELOW = 0.6   # 겹침 점수가 이보다 낮으면 "중간 강도에서 흐릿하게 겹쳐 보일 수 있어요" (쥐포 봉지 0.54, 병 0.63~0.88)
VER = 5            # 5 = 원본맞춤을 "보정본 + 원본 차이(글씨 둘레 뺌)"로 → 섞어도 글씨가 겹치지 않음. 4 = 누끼 칸 미리보기(원본맞춤누끼-web.png)도 만듦. 원본맞춤 만드는 방식이 바뀌면 올림 (옛 것은 다시 만듦). 3 = 모양은 보정본, 원본 배경은 원본 누끼로 빼고 틈은 보정본으로
_locks = {}
_glock = threading.Lock()

def _lock(d):
    with _glock: return _locks.setdefault(d, threading.Lock())

def _tool(*args):
    r = subprocess.run([os.path.join(BIN, "strength"), *map(str, args)], capture_output=True, text=True, timeout=300)
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception: return {"ok": False, "error": (r.stderr or r.stdout or "").strip()[-200:]}

def available():
    return os.path.exists(os.path.join(BIN, "strength")) if MAC else True

def _offset(d):
    """누끼.png 가 보정본에서 잘려 나온 자리. 옛 사진은 기록이 없어 누끼를 다시 따서 얻음 (같은 보정본이면 같은 누끼)"""
    rep = os.path.join(d, "작업", "누끼", "report.json")
    try: return tuple(json.load(open(rep, encoding="utf-8"))["cutout"]["offset"])
    except Exception: pass
    cutdir = os.path.join(d, "작업", "누끼"); os.makedirs(cutdir, exist_ok=True)
    ret = os.path.join(d, "보정.png")
    if MAC: subprocess.run([os.path.join(BIN, "retouch"), ret, cutdir, "--no-adjust", "--no-shadow"], capture_output=True, timeout=300)
    else:
        import pyvision; pyvision.cutout(ret, cutdir)
    try: off = tuple(json.load(open(rep, encoding="utf-8"))["cutout"]["offset"])
    except Exception: return None
    for f in ("누끼.png", "누끼-web.png"):   # 새로 딴 누끼와 자리가 맞아야 하므로 결과 누끼도 같은 것으로
        if os.path.exists(os.path.join(cutdir, f)):
            import shutil; shutil.copy(os.path.join(cutdir, f), os.path.join(d, f))
    return off

def info(d):
    try: return json.load(open(os.path.join(d, "강도.json"), encoding="utf-8"))
    except Exception: return None

def prep(d):
    """사진 폴더 d (결과물/<번호>) 에 원본맞춤을 만들어 둠. 이미 있으면 그대로. 반환 {ok, score, warn, ...}"""
    with _lock(d):
        old = info(d)
        if old and old.get("v") == VER and (old.get("ok") is False or os.path.exists(os.path.join(d, "원본맞춤-web.jpg"))):
            old.setdefault("cutWeb", CUT_WEB if os.path.exists(os.path.join(d, CUT_WEB)) else None); return old
        ret, cut = os.path.join(d, "보정.png"), os.path.join(d, "누끼.png")
        origs = [f for f in glob.glob(os.path.join(d, "작업", "원본.*")) if not f.endswith(".txt")]
        if not (os.path.exists(ret) and os.path.exists(cut) and origs): return {"ok": False, "error": "보정본·누끼·원본 중 없는 게 있어요"}
        if not available(): return {"ok": False, "error": "강도 도구가 아직 설치되지 않았어요 (시작하기를 다시 눌러 주세요)"}
        off = _offset(d)
        if not off: r = {"ok": False, "error": "누끼 자리를 못 찾음"}
        else:
            out = os.path.join(d, "원본맞춤.jpg")
            try:
                if MAC: r = _tool("prep", ret, origs[0], cut, off[0], off[1], out)
                else:
                    import pyvision; r = pyvision.strength_prep(ret, origs[0], cut, off[0], off[1], out)
            except Exception as e: r = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if r.get("ok"): r["warn"] = r.get("score", 0) < WARN_BELOW; r["offset"] = list(off)
        r["v"] = VER
        import shutil; shutil.rmtree(os.path.join(d, "강도"), ignore_errors=True)   # 옛 방식으로 섞어 둔 받기 파일
        if r.get("ok"):
            try: _cut_web(d, r["offset"])
            except Exception as e: r["cutWebError"] = f"{type(e).__name__}: {e}"[:200]
        with open(os.path.join(d, "강도.json"), "w", encoding="utf-8") as f: json.dump(r, f, ensure_ascii=False)
        r["cutWeb"] = CUT_WEB if os.path.exists(os.path.join(d, CUT_WEB)) else None
        return r

CUT_WEB = "원본맞춤누끼-web.png"

def _cut_web(d, off):
    """누끼 칸 미리보기용: 강도 0(원본 색)으로 섞은 누끼를 화면 크기(1400)로. 화면은 이 위에 누끼-web 을 투명도로 겹침"""
    od = os.path.join(d, "강도"); os.makedirs(od, exist_ok=True)
    o1, o2 = os.path.join(od, "보정-0.png"), os.path.join(od, "누끼-0.png")
    args = (os.path.join(d, "보정.png"), os.path.join(d, "원본맞춤.jpg"), os.path.join(d, "누끼.png"), off[0], off[1], 0, o1, o2)
    if MAC: res = _tool("mix", *args)
    else:
        import pyvision; res = pyvision.strength_mix(*args)
    if not res.get("ok"): raise RuntimeError(res.get("error") or "섞기 실패")
    dst = os.path.join(d, CUT_WEB)
    if MAC:   # sips -Z 는 작은 그림을 키우기도 해서, 1400 보다 클 때만 줄임
        wh = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", o2], capture_output=True, text=True).stdout.split()
        big = max(int(wh[i + 1]) for i, t in enumerate(wh) if t in ("pixelWidth:", "pixelHeight:")) > 1400
        if big: subprocess.run(["sips", "-Z", "1400", o2, "--out", dst], capture_output=True, timeout=120)
        else: import shutil; shutil.copy(o2, dst)
    else:
        from PIL import Image
        im = Image.open(o2); im.thumbnail((1400, 1400), Image.LANCZOS); im.save(dst)
    if not os.path.exists(dst): raise RuntimeError("누끼 미리보기를 못 만듦")

def ai_weight(s):
    """막대 값 s(0~100) → 실제로 섞는 AI 비율(0~100). AI 쪽으로 기운 비율 (2026-12-01 망고: 50%에서 보정이 너무 약해 보임)
    원본 쪽 몫 = (1 - s)^2 → 50%면 원본 느낌 1/4만. 화면(templates/index.html aiW)도 같은 식"""
    t = 1 - max(0, min(100, s)) / 100
    return 100 * (1 - t * t)

def mix(d, s):
    """강도 s(0~100)로 섞은 (보정본, 누끼) 파일 경로. 100이면 원래 파일 그대로"""
    s = max(0, min(100, int(s)))
    if s >= 100: return os.path.join(d, "보정.png"), os.path.join(d, "누끼.png")
    r = prep(d)
    if not r.get("ok"): raise RuntimeError(r.get("error") or "강도 준비 실패")
    od = os.path.join(d, "강도"); os.makedirs(od, exist_ok=True)
    o1, o2 = os.path.join(od, f"보정-{s}.png"), os.path.join(od, f"누끼-{s}.png")
    with _lock(d):
        if not (os.path.exists(o1) and os.path.exists(o2)):
            args = (os.path.join(d, "보정.png"), os.path.join(d, "원본맞춤.jpg"), os.path.join(d, "누끼.png"), r["offset"][0], r["offset"][1], round(ai_weight(s), 2), o1, o2)
            if MAC: res = _tool("mix", *args)
            else:
                import pyvision; res = pyvision.strength_mix(*args)
            if not res.get("ok"): raise RuntimeError(res.get("error") or "섞기 실패")
    return o1, o2

def recut(d, clear):
    """누끼만 다시 따기 (2026-12-02 망고: 투명 재질이 빠지는 경우). clear=True 면 투명 재질 방식, False 면 원래 방식으로 되돌림.
    보정본은 그대로. 누끼가 바뀌면 강도 막대 준비물(원본맞춤 등)도 다시 만들어야 해서 지움"""
    with _lock(d):
        ret, cutdir = os.path.join(d, "보정.png"), os.path.join(d, "작업", "누끼")
        if not os.path.exists(ret): return {"ok": False, "error": "보정본이 없어요"}
        os.makedirs(cutdir, exist_ok=True)
        for f in ("누끼.png", "누끼-web.png", "report.json"):
            try: os.remove(os.path.join(cutdir, f))
            except OSError: pass
        try:
            if MAC: subprocess.run([os.path.join(BIN, "retouch"), ret, cutdir, "--no-adjust", "--no-shadow"] + (["--clear"] if clear else []), capture_output=True, timeout=300)
            else:
                import pyvision; pyvision.cutout(ret, cutdir, clear=clear)
        except Exception as e: return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
        if not all(os.path.exists(os.path.join(cutdir, f)) for f in ("누끼.png", "누끼-web.png", "report.json")):
            return {"ok": False, "error": "누끼를 다시 따지 못했어요"}
        import shutil
        for f in ("누끼.png", "누끼-web.png"): shutil.copy(os.path.join(cutdir, f), os.path.join(d, f))
        for f in ("강도.json", "원본맞춤.jpg", "원본맞춤-web.jpg", CUT_WEB):
            try: os.remove(os.path.join(d, f))
            except OSError: pass
        shutil.rmtree(os.path.join(d, "강도"), ignore_errors=True)
        pp = os.path.join(d, "progress.json")
        try:
            P = json.load(open(pp, encoding="utf-8")); P["clearCut"] = bool(clear)
            with open(pp, "w", encoding="utf-8") as f: json.dump(P, f, ensure_ascii=False, indent=1)
        except Exception: pass
        return {"ok": True, "clear": bool(clear)}

if __name__ == "__main__":   # 시험: python3 strength.py <사진 폴더> [강도]
    print(prep(sys.argv[1]))
    if len(sys.argv) > 2: print(mix(sys.argv[1], sys.argv[2]))
