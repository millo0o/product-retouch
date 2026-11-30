# GPT 사용량 기록: 보정할 때 쓴 토큰과 ChatGPT 요금제 사용 한도(주간 %)를 모아 대시보드에 보여 줌
#   사용기록.jsonl : GPT 부를 때마다 한 줄 (시각, 글/그림, 토큰, 사진 번호)
#   사용한도.json  : Codex 세션 기록에 남는 가장 최근 사용 한도 (요금제 한도 몇 % 썼는지, 언제 다시 차는지)
import datetime, glob, json, os, threading, time
import config

LOG = os.path.join(config.WORK_DIR, "사용기록.jsonl")
LIMIT = os.path.join(config.WORK_DIR, "사용한도.json")
_lock = threading.Lock()

def _rate_limits(tid):
    """Codex 세션 기록(sessions/연/월/일/rollout-...-<번호>.jsonl)에서 마지막 사용 한도 정보"""
    if not tid: return None
    for _ in range(3):   # 기록이 조금 늦게 써질 수 있음
        fs = glob.glob(os.path.join(config.CODEX_HOME, "sessions", "*", "*", "*", f"*{tid}.jsonl"))
        if fs: break
        time.sleep(1)
    rl = None
    for f in fs:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"rate_limits"' not in line: continue
                try: e = json.loads(line)
                except Exception: continue
                stack = [e]
                while stack:   # 어디에 들어 있든 rate_limits 칸 찾기
                    x = stack.pop()
                    if isinstance(x, dict):
                        if isinstance(x.get("rate_limits"), dict): rl = x["rate_limits"]
                        stack.extend(x.values())
                    elif isinstance(x, list): stack.extend(x)
    return rl

def record(kind, use, tid, job):
    row = {"t": time.time(), "kind": kind, "job": job,
           "in": int(use.get("input_tokens", 0)), "cached": int(use.get("cached_input_tokens", 0)),
           "out": int(use.get("output_tokens", 0))}
    os.makedirs(config.WORK_DIR, exist_ok=True)
    with _lock, open(LOG, "a", encoding="utf-8") as f: f.write(json.dumps(row, ensure_ascii=False) + "\n")
    rl = _rate_limits(tid)
    if rl:
        tmp = LIMIT + f".{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f: json.dump({"t": time.time(), "rate_limits": rl}, f, ensure_ascii=False)
        os.replace(tmp, LIMIT)

def _window(w):
    if not w: return None
    m = w.get("window_minutes") or 0
    name = "이번 주" if m >= 7 * 24 * 60 - 60 else ("5시간" if 0 < m <= 6 * 60 else (f"{round(m / 60)}시간" if m < 24 * 60 else f"{round(m / 1440)}일"))
    return {"name": name, "used": w.get("used_percent"), "resets": w.get("resets_at")}

def summary(jobs_done_today=0):
    """오늘 쓴 양 + 최근 사용 한도"""
    start = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    s = {"calls": 0, "images": 0, "tokens": 0, "photos": jobs_done_today}
    try:
        with open(LOG, encoding="utf-8") as f:
            for line in f:
                try: r = json.loads(line)
                except Exception: continue
                if r.get("t", 0) < start: continue
                s["calls"] += 1; s["images"] += r.get("kind") == "image"
                s["tokens"] += r.get("in", 0) + r.get("out", 0)
    except FileNotFoundError: pass
    try:
        d = json.load(open(LIMIT, encoding="utf-8")); rl = d["rate_limits"]
        s["limits"] = [w for w in (_window(rl.get("primary")), _window(rl.get("secondary"))) if w and w["used"] is not None]
        cr = rl.get("credits") or {}
        if cr.get("has_credits") or cr.get("unlimited"): s["credits"] = "무제한" if cr.get("unlimited") else cr.get("balance")
        s["plan"] = rl.get("plan_type"); s["limitAt"] = d.get("t")
    except Exception: pass
    return s
