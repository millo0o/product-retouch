#!/usr/bin/env python3
"""제품 보정 대시보드 서버 (이 맥 127.0.0.1에서만 열림). 표준 라이브러리만 씀.
  GET  /                  대시보드 화면 (templates/index.html)
  POST /api/upload        사진 한 장 올리기 (본문 = 파일, 헤더 X-Name = encodeURIComponent(파일 이름)) → 바로 보정 대기열에
  GET  /api/jobs          작업 목록 (화면이 1초마다 읽음 = 실시간)
  POST /api/retry?id=     처음부터 다시 보정 (&mode=fix 보정본은 두고 글씨 검사·고치기만 / &mode=deep 빠른 보정본을 이어 꼼꼼 보정 / &mode=fast 처음부터 빠른 보정)
  (올리기 헤더 X-Mode = fast|deep, 기본 fast)
  POST /api/remove?id=    목록에서 빼기 (파일은 휴지통 폴더로 이동, 지우지 않음)
  GET  /files/<id>/<파일>  결과 이미지 (?dl=1 이면 "원본이름_누끼.png" 이름으로 다운로드)
  GET  /api/zip?ids=a,b&kinds=retouched,cutout,white   여러 장 한꺼번에 zip 다운로드
  POST /api/remove?id= | ids=a,b | all=1   목록에서 빼기 (하나·선택·전체, 파일은 _휴지통)
  POST /api/recut?id=&clear=1|0   누끼만 다시 따기 (투명 재질 / 원래 방식)
  GET  /api/strength?id=   보정 강도 막대 준비 (원본맞춤-web.jpg + 겹침 점수) / /api/strength/dl?id=&s=0~100&kind=retouched|cutout 그 강도로 받기
  GET  /api/account        지금 GPT(ChatGPT) 계정 이메일·요금제 + 계정 바꾸기 진행 상태
  POST /api/account/switch 계정 바꾸기 시작 (codex login → 브라우저에서 새 계정으로 로그인) / cancel 그만두기
사용법: server.py [작업 폴더] [포트]   (안 주면 config.json → 기본 ~/Desktop/제품보정, 8767)
  --open : 켜고 나서 기본 브라우저로 대시보드 열기 (윈도우·맥 바로가기용)
"""
import http.server, json, os, sys, threading, subprocess, datetime, uuid, zipfile, io, shutil, urllib.parse, time, queue

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
SKILL = config.ROOT
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
WORK = os.path.realpath(os.path.expanduser(ARGS[0])) if ARGS else config.WORK_DIR
PORT = int(ARGS[1]) if len(ARGS) > 1 else config.PORT
ORIG, OUT, TRASH = (os.path.join(WORK, d) for d in ("원본", "결과물", "_휴지통"))
for d in (ORIG, OUT, TRASH): os.makedirs(d, exist_ok=True)
JOBS = os.path.join(WORK, "jobs.json")
INDEX = os.path.join(SKILL, "templates", "index.html")
KINDS = {"retouched": ("보정.png", "보정"), "cutout": ("누끼.png", "누끼")}
PIPELINE = os.path.join(SKILL, "scripts", "pipeline.py")
WORKERS = config.WORKERS   # 동시에 보정하는 사진 수 (한 장 안에서도 GPT를 여러 번 동시에 부름)
PYENV = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")   # 윈도우에서도 한글 파일을 UTF-8로

lock = threading.Lock()
q = queue.Queue()
jobs = []          # 새 것이 앞

def now(): return datetime.datetime.now().astimezone().isoformat(timespec="seconds")

def save():
    tmp = JOBS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(jobs, f, ensure_ascii=False, indent=1)
    os.replace(tmp, JOBS)

def load():
    global jobs
    try: jobs = json.load(open(JOBS))
    except Exception: jobs = []
    for j in jobs:   # 서버가 꺼질 때 하던 일은 다시 대기열로
        if j["status"] in ("대기", "보정 중"): j["status"] = "대기"; q.put(j["id"])

# ---------- GPT 계정 바꾸기 ----------
LOGIN = {"state": "", "url": "", "proc": None, "msg": "", "before": None}
def _login_watch(p):
    import re
    for line in p.stdout:
        m = re.search(r"https://auth\.openai\.com/\S+", line)
        if m: LOGIN["url"] = m.group(0)
    p.wait()
    if LOGIN["proc"] is not p: return   # 그만두기 눌렀음
    a = config.account()
    if p.returncode == 0 and a.get("loggedIn"):
        LOGIN.update(state="done", msg="")
    else:
        LOGIN.update(state="failed", msg="로그인이 끝나지 않았어요. 다시 해 주세요.")
    LOGIN["proc"] = None

def login_start():
    if LOGIN["proc"]: return
    LOGIN.update(state="waiting", url="", msg="", before=config.account().get("email"))
    # 지금 계정은 로그인이 끝나야 새 계정으로 바뀜 (중간에 그만둬도 옛 계정 그대로)
    p = subprocess.Popen([config.CODEX, "login"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         text=True, encoding="utf-8", errors="replace", env=config.codex_env())
    LOGIN["proc"] = p
    threading.Thread(target=_login_watch, args=(p,), daemon=True).start()

def login_cancel():
    p = LOGIN["proc"]; LOGIN.update(proc=None, state="", url="", msg="")
    if p:
        try: p.kill()
        except Exception: pass

def find(jid):
    return next((j for j in jobs if j["id"] == jid), None)

def worker():
    while True:
        jid = q.get()
        with lock:
            j = find(jid)
            if not j or j["status"] != "대기": continue
            j["status"] = "보정 중"; j["started"] = now(); save()
        d = os.path.join(OUT, jid)
        mode = j.pop("mode", "")
        keep = mode in ("fix", "deep") and os.path.exists(os.path.join(d, "progress.json"))
        if not keep: shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
        flag = {"fix": ["--fix-only"], "deep": ["--deep"]}.get(mode, []) if keep else []
        if j.get("quality", "deep") == "fast" and mode != "deep" and not flag: flag = ["--fast"]
        if mode == "deep" or (mode == "" and j.get("quality") == "deep"): j["quality"] = "deep"
        if mode == "deep" and not keep: flag = []   # 이어 쓸 게 없으면 처음부터 꼼꼼 보정
        with lock: save()
        cmd = [sys.executable, PIPELINE, os.path.join(ORIG, j["file"]), d] + flag
        try:
            with open(os.path.join(d, "실행기록.txt"), "w", encoding="utf-8") as lf:
                r = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, text=True, timeout=3600, env=PYENV)
            rep = {}
            try: rep = json.load(open(os.path.join(d, "progress.json")))
            except Exception: pass
            msg = [rep.get("error", "")]
            ok = r.returncode == 0 and rep.get("done")
            with lock:
                j["status"] = "완료" if ok else "실패"; j.pop("deepFrom", None)
                j["report"] = rep; j["message"] = rep.get("error") or msg[0]; j["done"] = now(); save()
        except Exception as e:
            with lock: j["status"] = "실패"; j["message"] = str(e); j["done"] = now(); save()

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)): body = json.dumps(body, ensure_ascii=False).encode()
        if isinstance(body, str): body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)

    def parsed(self):
        u = urllib.parse.urlparse(self.path)
        return urllib.parse.unquote(u.path), {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}

    def do_GET(self):
        path, qs = self.parsed()
        if path in ("/", "/index.html"):
            try: return self.send(200, open(INDEX, "rb").read(), "text/html; charset=utf-8")
            except FileNotFoundError: return self.send(200, "<h1>화면 준비 중</h1>", "text/html; charset=utf-8")
        if path == "/api/news":   # 자동 업데이트 뒤 바뀐 점 (updater.py 가 새소식.json 을 남김)
            try: return self.send(200, json.load(open(os.path.join(SKILL, "새소식.json"), encoding="utf-8")))
            except Exception: return self.send(200, {})
        if path == "/api/usage":   # 오늘 보정 장수 · 쓴 토큰 · 요금제 사용 한도 (화면 위 알림 띠)
            import usage
            today = datetime.date.today().isoformat()
            with lock:
                done = sum(1 for j in jobs if j["status"] == "완료" and str(j.get("done", "")).startswith(today))
                running = sum(1 for j in jobs if j["status"] == "보정 중"); waiting = sum(1 for j in jobs if j["status"] == "대기")
            u = usage.summary(done); u.update({"running": running, "waiting": waiting})
            return self.send(200, u)
        if path == "/api/account":
            a = config.account()
            a.update(login=LOGIN["state"], url=LOGIN["url"], msg=LOGIN["msg"], changed=bool(LOGIN["before"] and a.get("email") != LOGIN["before"]))
            return self.send(200, a)
        if path == "/api/jobs":
            with lock:
                out = []
                for j in jobs:
                    j2 = dict(j)
                    if j["status"] in ("보정 중", "완료", "실패"):   # 진행 파일을 바로 읽어 붙임 (실시간, 저장된 옛 기록보다 정확)
                        try: j2["report"] = json.load(open(os.path.join(OUT, j["id"], "progress.json")))
                        except Exception: pass
                    out.append(j2)
                return self.send(200, {"jobs": out, "queue": q.qsize()})
        if path.startswith("/files/"):
            parts = path[len("/files/"):].split("/")
            if len(parts) < 2 or ".." in parts or not find(parts[0]): return self.send(404, {"error": "없음"})
            fp = os.path.join(OUT, *parts)
            if not os.path.isfile(fp): return self.send(404, {"error": "없음"})
            ext = os.path.splitext(fp)[1].lower()
            ctype = {".png": "image/png", ".jpg": "image/jpeg", ".json": "application/json"}.get(ext, "application/octet-stream")
            extra = {}
            if qs.get("dl"):
                base = os.path.splitext(find(parts[0])["name"])[0]
                label = next((v[1] for v in KINDS.values() if v[0] == parts[-1]), os.path.splitext(parts[-1])[0])
                extra["Content-Disposition"] = "attachment; filename*=UTF-8''" + urllib.parse.quote(f"{base}_{label}{ext}")
            return self.send(200, open(fp, "rb").read(), ctype, extra)
        if path == "/api/strength":   # 보정 강도 막대 준비 (원본을 보정본 자리에 맞춰 겹친 사진, 처음 한 번 몇 초)
            j = find(qs.get("id", ""))
            if not j or j["status"] != "완료": return self.send(404, {"ok": False, "error": "완료된 사진이 아니에요"})
            import strength
            r = strength.prep(os.path.join(OUT, j["id"]))
            return self.send(200, dict(r, web="원본맞춤-web.jpg") if r.get("ok") else r)
        if path == "/api/strength/dl":   # 고른 강도로 보정본(kind=retouched) 또는 누끼(kind=cutout) 받기
            j = find(qs.get("id", ""))
            if not j or j["status"] != "완료": return self.send(404, {"error": "없음"})
            import strength
            try: s = max(0, min(100, int(qs.get("s", "100"))))
            except ValueError: s = 100
            try: f1, f2 = strength.mix(os.path.join(OUT, j["id"]), s)
            except Exception as e: return self.send(500, {"error": str(e)})
            kind = qs.get("kind", "retouched")
            fp = f2 if kind == "cutout" else f1
            label = KINDS.get(kind, KINDS["retouched"])[1] + ("" if s >= 100 else f"_강도{s}")
            name = f"{os.path.splitext(j['name'])[0]}_{label}.png"
            return self.send(200, open(fp, "rb").read(), "image/png", {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(name)})
        if path == "/api/zip":
            ids = [i for i in qs.get("ids", "").split(",") if i]
            kinds = [k for k in qs.get("kinds", "retouched,cutout").split(",") if k in KINDS]
            buf = io.BytesIO(); used = set()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                for jid in ids:
                    j = find(jid)
                    if not j or j["status"] != "완료": continue
                    base = os.path.splitext(j["name"])[0]
                    for k in kinds:
                        fn, label = KINDS[k]; fp = os.path.join(OUT, jid, fn)
                        if not os.path.isfile(fp): continue
                        arc = f"{label}/{base}_{label}{os.path.splitext(fn)[1]}"
                        n = 2
                        while arc in used: arc = f"{label}/{base}_{label}({n}){os.path.splitext(fn)[1]}"; n += 1
                        used.add(arc); z.write(fp, arc)
            name = "제품보정_" + datetime.datetime.now().strftime("%Y%m%d_%H%M") + ".zip"
            return self.send(200, buf.getvalue(), "application/zip", {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(name)})
        return self.send(404, {"error": "없음"})

    def do_POST(self):
        path, qs = self.parsed()
        if path == "/api/upload":
            name = os.path.basename(urllib.parse.unquote(self.headers.get("X-Name", "photo.jpg"))) or "photo.jpg"
            n = int(self.headers.get("Content-Length", 0))
            if n <= 0 or n > 200 * 1024 * 1024: return self.send(400, {"error": "파일 크기 문제"})
            data = self.rfile.read(n)
            jid = datetime.datetime.now().strftime("%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
            ext = os.path.splitext(name)[1].lower() or ".jpg"
            fn = jid + ext
            with open(os.path.join(ORIG, fn), "wb") as f: f.write(data)
            qual = "deep" if self.headers.get("X-Mode") == "deep" else "fast"
            j = {"id": jid, "name": name, "file": fn, "status": "대기", "created": now(), "quality": qual}
            with lock: jobs.insert(0, j); save()
            q.put(jid)
            return self.send(200, j)
        if path == "/api/retry":
            with lock:
                j = find(qs.get("id", ""))
                if not j: return self.send(404, {"error": "없음"})
                m = qs.get("mode", "")
                if m in ("fix", "deep"): j["mode"] = m
                if m == "deep": j["quality"] = "deep"; j["deepFrom"] = True
                if m == "fast": j["quality"] = "fast"
                j["status"] = "대기"; j.pop("report", None); j.pop("message", None); save()
            q.put(j["id"]); return self.send(200, j)
        if path == "/api/account/switch":
            with lock: busy = any(j["status"] in ("보정 중", "대기") for j in jobs)
            if busy: return self.send(409, {"error": "보정 중이거나 기다리는 사진이 있어요. 다 끝난 뒤에 바꿔 주세요."})
            try: login_start()
            except Exception as e: return self.send(500, {"error": f"로그인 창을 열지 못했어요: {e}"})
            return self.send(200, {"ok": True})
        if path == "/api/account/cancel":
            login_cancel(); return self.send(200, {"ok": True})
        if path == "/api/account/ack":
            LOGIN.update(state="", url="", msg="", before=None); return self.send(200, {"ok": True})
        if path == "/api/news/seen":
            try: os.remove(os.path.join(SKILL, "새소식.json"))
            except OSError: pass
            return self.send(200, {"ok": True})
        if path == "/api/recut":   # 누끼만 다시 따기 (clear=1 투명 재질 / clear=0 원래 방식으로 되돌림), 몇 초
            j = find(qs.get("id", ""))
            if not j or j["status"] != "완료": return self.send(404, {"ok": False, "error": "완료된 사진이 아니에요"})
            import strength
            return self.send(200, strength.recut(os.path.join(OUT, j["id"]), qs.get("clear") == "1"))
        if path == "/api/remove":   # id=하나 / ids=a,b,c (선택 삭제) / all=1 (전체 삭제). 파일은 _휴지통으로. 보정 중인 사진은 여러 장 지울 때 건너뜀
            many = "ids" in qs or qs.get("all") == "1"
            with lock:
                if qs.get("all") == "1": pick = list(jobs)
                else: pick = [j for j in (find(i) for i in (qs.get("ids") or qs.get("id", "")).split(",") if i) if j]
                if not pick: return self.send(404, {"error": "없음"})
                busy = [j for j in pick if many and j["status"] == "보정 중"]
                gone = [j for j in pick if j not in busy]
                for j in gone: jobs.remove(j)
                save()
            for j in gone:
                for src in (os.path.join(ORIG, j["file"]), os.path.join(OUT, j["id"])):
                    if os.path.exists(src): shutil.move(src, os.path.join(TRASH, os.path.basename(src)))
            return self.send(200, {"ok": True, "removed": [j["id"] for j in gone], "skipped": len(busy)})
        return self.send(404, {"error": "없음"})

if __name__ == "__main__":
    try: srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H)
    except OSError:   # 이미 켜져 있음 → 화면만 열고 끝
        print(f"이미 켜져 있어요: http://127.0.0.1:{PORT}", flush=True)
        if "--open" in sys.argv: import webbrowser; webbrowser.open(f"http://127.0.0.1:{PORT}/")
        sys.exit(0)
    load()
    for _ in range(WORKERS): threading.Thread(target=worker, daemon=True).start()
    print(f"제품 보정 대시보드: http://127.0.0.1:{PORT}  (작업 폴더 {WORK})", flush=True)
    if "--open" in sys.argv:
        import webbrowser; threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}/")).start()
    srv.serve_forever()
