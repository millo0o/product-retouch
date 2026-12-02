# 맥 전용 도구(bin/ocr, labelfit, stack, retouch 누끼)를 파이썬으로 옮긴 것 — 윈도우·맥 공통.
#   글씨 읽기 = RapidOCR(PP-OCRv5 한국어 모델, onnxruntime — PaddleOCR보다 훨씬 가볍고 빠름), 겹쳐 맞추기 = OpenCV(SIFT + 호모그래피), 누끼 = rembg
# 결과 모양(좌표·JSON 칸 이름)은 맥 도구와 똑같이 맞춰서 pipeline.py 가 엔진만 바꿔 쓸 수 있게 함.
import os, threading
import numpy as np
import cv2
from PIL import Image, ImageOps

_lock = threading.Lock()
_ocr = None
MAX_SIDE = 4000   # 글씨 읽기 전에 키울 때 최대 크기 (CPU에서 너무 느려지지 않게)

def _engine():
    global _ocr
    if _ocr is None:
        from rapidocr import RapidOCR, LangRec, OCRVersion, ModelType
        _ocr = RapidOCR(params={"Rec.lang_type": LangRec.KOREAN, "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.model_type": ModelType.MOBILE,
                                "Det.ocr_version": OCRVersion.PPOCRV5, "Det.model_type": ModelType.MOBILE,
                                "Global.use_cls": False, "Global.log_level": "error",
                                "Det.limit_type": "max", "Det.limit_side_len": MAX_SIDE})
    return _ocr

def load(path):
    """사진을 RGB numpy로 (휴대폰 사진 회전 정보 반영, 투명은 흰 바탕)"""
    im = ImageOps.exif_transpose(Image.open(path))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA"); bg = Image.new("RGBA", im.size, (255, 255, 255, 255)); im = Image.alpha_composite(bg, im)
    return np.array(im.convert("RGB"))

def _read(rgb):
    """[(글자, 점수, (x0,y0,x1,y1))] — rgb 그림 좌표"""
    with _lock:
        r = _engine()(np.ascontiguousarray(rgb[:, :, ::-1]))   # BGR로 넘김
    out = []
    if r is None or r.txts is None: return out
    for t, sc, p in zip(r.txts, r.scores, r.boxes):
        p = np.array(p).reshape(-1, 2)
        if not str(t).strip(): continue
        out.append((str(t), float(sc), (float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))))
    return out

def _char_box(text, find, box, vertical=False):
    """줄 상자 안에서 find 글자가 차지하는 자리 (글자 수 비율로 나눔 — 글자별 상자를 안 줌)"""
    i = text.find(find)
    if i < 0: return None
    x0, y0, x1, y1 = box
    def wt(c): return 0.55 if (c.isascii() and not c.isupper()) or c in " .,:;()·-" else 1.0
    tot = sum(wt(c) for c in text) or 1
    a = sum(wt(c) for c in text[:i]) / tot; b = sum(wt(c) for c in text[:i + len(find)]) / tot
    if vertical: return (x0, y0 + (y1 - y0) * a, x1, y0 + (y1 - y0) * b)
    return (x0 + (x1 - x0) * a, y0, x0 + (x1 - x0) * b, y1)

def ocr(path, scale=2.0, region=None, rot=False, find=None, img=None):
    """맥 bin/ocr 와 같은 결과: [{"text","conf","x","y","w","h","rot"}] 좌표는 원본 사진 픽셀(왼쪽 위 기준)"""
    full = img if img is not None else load(path)
    FH, FW = full.shape[:2]
    rx, ry, rw, rh = 0, 0, FW, FH
    if region:
        x, y, w, h = [float(v) for v in region]
        x0, y0 = max(0, int(x)), max(0, int(y)); x1, y1 = min(FW, int(x + w)), min(FH, int(y + h))
        if x1 <= x0 or y1 <= y0: return []
        rx, ry, rw, rh = x0, y0, x1 - x0, y1 - y0
    crop = full[ry:ry + rh, rx:rx + rw]
    s = min(float(scale), MAX_SIDE / max(rw, rh)) if max(rw, rh) * float(scale) > MAX_SIDE else float(scale)
    s = max(s, 0.2)
    im = cv2.resize(crop, (max(1, int(rw * s)), max(1, int(rh * s))), interpolation=cv2.INTER_LANCZOS4) if s != 1 else crop
    out = []
    def emit(t, c, b, r):
        x0, y0, x1, y1 = b
        if find:
            cb = _char_box(t, find, b, vertical=bool(r))
            if cb is None: return
            x0, y0, x1, y1 = cb
        out.append({"text": t, "conf": round(c, 2), "x": int(rx + x0 / s), "y": int(ry + y0 / s),
                    "w": int((x1 - x0) / s), "h": int((y1 - y0) / s), "rot": r})
    for t, c, b in _read(im):
        emit(t, c, b, False)
    if rot:
        H, W = im.shape[:2]
        # left: 시계 반대로 90도 돌려 읽기 (아래→위 세로 글씨), right: 시계 방향 (위→아래 세로 글씨)
        for name, code in (("left", cv2.ROTATE_90_CLOCKWISE), ("right", cv2.ROTATE_90_COUNTERCLOCKWISE)):
            r_im = cv2.rotate(im, code)
            for t, c, (a0, b0, a1, b1) in _read(r_im):
                if code == cv2.ROTATE_90_CLOCKWISE:      # 돌린 그림 (u,v) ← 원래 (x,y): u = H-1-y, v = x
                    x0, x1 = b0, b1; y0, y1 = H - a1, H - a0
                else:                                    # u = y, v = W-1-x
                    x0, x1 = W - b1, W - b0; y0, y1 = a0, a1
                if (y1 - y0) < (x1 - x0) * 1.5: continue   # 가로 글씨는 이미 읽었음 (세로 글씨만)
                if find:
                    cb = _char_box(t, find, (x0, y0, x1, y1), vertical=True)
                    if cb is None: continue
                    if code == cv2.ROTATE_90_CLOCKWISE:   # 아래→위로 쓰인 글씨는 글자 순서가 y와 반대
                        cy0, cy1 = cb[1], cb[3]; cb = (x0, y0 + (y1 - cy1), x1, y0 + (y1 - cy0))
                    out.append({"text": t, "conf": round(c, 2), "x": int(rx + cb[0] / s), "y": int(ry + cb[1] / s),
                                "w": int((cb[2] - cb[0]) / s), "h": int((cb[3] - cb[1]) / s), "rot": name})
                else:
                    out.append({"text": t, "conf": round(c, 2), "x": int(rx + x0 / s), "y": int(ry + y0 / s),
                                "w": int((x1 - x0) / s), "h": int((y1 - y0) / s), "rot": name})
    return out

def stack(out, width, files):
    """그림 두 장씩 한 쌍으로 같은 폭에 맞춰 위아래로 쌓기 (쌍 사이 회색 줄)"""
    W = int(float(width)); imgs = []
    for f in files:
        try: a = load(f)
        except Exception: continue
        h = max(1, int(a.shape[0] * W / a.shape[1]))
        imgs.append(cv2.resize(a, (W, h), interpolation=cv2.INTER_LANCZOS4))
    gin, gpair = 16, 70
    total = sum(i.shape[0] for i in imgs) + sum(gin if k % 2 == 0 else gpair for k in range(len(imgs) - 1))
    can = np.full((max(1, total), W, 3), 255, np.uint8); y = 0
    for k, i in enumerate(imgs):
        can[y:y + i.shape[0]] = i; y += i.shape[0]
        if k < len(imgs) - 1:
            g = gin if k % 2 == 0 else gpair
            if k % 2 == 1: can[y + g // 2 - 3:y + g // 2 + 3] = 153
            y += g
    Image.fromarray(can).save(out)

def labelfit(base, patch, x, y, w, h, out, scale=2.0, mode="text"):
    """AI 조각(patch)을 AI 보정본(base)의 (x,y,w,h) 자리에 정확히 겹쳐 맞춤. 결과는 base를 scale배 키운 크기. 실패하면 False"""
    B0 = load(base); P0 = load(patch); scale = float(scale)
    B = cv2.resize(B0, (int(B0.shape[1] * scale), int(B0.shape[0] * scale)), interpolation=cv2.INTER_LANCZOS4) if scale != 1 else B0.copy()
    X, Y, Wd, Hd = [int(round(float(v) * scale)) for v in (x, y, w, h)]
    X, Y = max(0, X), max(0, Y); Wd = min(Wd, B.shape[1] - X); Hd = min(Hd, B.shape[0] - Y)
    ref = B[Y:Y + Hd, X:X + Wd]
    P = cv2.resize(P0, (Wd, Hd), interpolation=cv2.INTER_LANCZOS4)
    # 정밀 맞춤: SIFT 특징점 → 호모그래피 (patch → ref)
    g1, g2 = cv2.cvtColor(P, cv2.COLOR_RGB2GRAY), cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY)
    sift = cv2.SIFT_create(nfeatures=6000)
    k1, d1 = sift.detectAndCompute(g1, None); k2, d2 = sift.detectAndCompute(g2, None)
    if d1 is None or d2 is None or len(k1) < 8 or len(k2) < 8:
        print("맞춤 실패: 특징점 부족"); return False
    m = cv2.BFMatcher(cv2.NORM_L2).knnMatch(d1, d2, k=2)
    good = [a for a, b in (p for p in m if len(p) == 2) if a.distance < 0.75 * b.distance]
    if len(good) < 12: print("맞춤 실패: 맞는 점", len(good)); return False
    src = np.float32([k1[g.queryIdx].pt for g in good]); dst = np.float32([k2[g.trainIdx].pt for g in good])
    M, inl = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
    if M is None or inl is None or inl.sum() < 10: print("맞춤 실패: 호모그래피"); return False
    # 너무 크게 비틀리면 잘못 맞춘 것
    corners = np.float32([[0, 0], [Wd, 0], [Wd, Hd], [0, Hd]]).reshape(-1, 1, 2)
    moved = cv2.perspectiveTransform(corners, M).reshape(-1, 2)
    if np.abs(moved - corners.reshape(-1, 2)).max() > 0.25 * max(Wd, Hd): print("맞춤 실패: 너무 많이 비틀림"); return False
    warped = cv2.warpPerspective(P, M, (Wd, Hd), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
    print("맞춤 변환:", " ".join(f"{v:.3f}" for v in M.ravel()), "맞는 점", int(inl.sum()))

    feather = max(4.0, min(Wd, Hd) / 10)
    def rect_mask():
        mk = np.zeros((Hd, Wd), np.float32); f = int(feather * 1.5)
        mk[f:Hd - f, f:Wd - f] = 1
        return cv2.GaussianBlur(mk, (0, 0), feather / 2)
    def text_mask():
        boxes = [l for l in ocr(None, 1, img=ref)]
        if not boxes: return rect_mask()
        hs = sorted(b["h"] for b in boxes); lh = max(6, hs[len(hs) // 2])
        x0 = min(b["x"] for b in boxes) - lh * 1.5; y0 = min(b["y"] for b in boxes) - lh * 1.5
        x1 = max(b["x"] + b["w"] for b in boxes) + lh * 1.5; y1 = max(b["y"] + b["h"] for b in boxes) + lh * 1.5
        x0, y0 = max(x0, lh * 0.5), max(y0, lh * 0.5); x1, y1 = min(x1, Wd - lh * 0.5), min(y1, Hd - lh * 0.5)
        mk = np.zeros((Hd, Wd), np.float32); mk[int(y0):int(y1), int(x0):int(x1)] = 1
        return cv2.GaussianBlur(mk, (0, 0), lh * 0.4)
    def label_mask():
        r, g, b = [ref[:, :, i].astype(int) for i in range(3)]
        pink = ((r - g > 18) & (r - b > 12) & (r > 120)).astype(np.uint8) * 255
        close, shrink = max(1, int(Wd / 40)), max(1, int(Wd / 150))
        k1 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * close + 1, 2 * close + 1))
        k2 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * (close + shrink) + 1, 2 * (close + shrink) + 1))
        mk = cv2.erode(cv2.dilate(pink, k1), k2).astype(np.float32) / 255
        return cv2.GaussianBlur(mk, (0, 0), max(0.5, shrink * 0.6))
    mk = {"rect": rect_mask, "label": label_mask}.get(mode, text_mask)()
    mk3 = np.clip(mk, 0, 1)[:, :, None]
    blended = (warped.astype(np.float32) * mk3 + ref.astype(np.float32) * (1 - mk3)).round().clip(0, 255).astype(np.uint8)
    B[Y:Y + Hd, X:X + Wd] = blended
    Image.fromarray(B).save(out)
    Image.fromarray((mk * 255).clip(0, 255).astype(np.uint8)).save(out + ".mask.png")
    print("저장:", out, B.shape[1], "x", B.shape[0])
    return True

_rembg = None
def clear_mask(I, A):
    """투명 재질용 (2026-12-02 망고: 투명 봉지·병이 라벨만 남고 빠짐). 누끼 버튼으로 고를 때만 씀.
    기본 누끼 A 에 '배경과 다른 곳 + 또렷한 윤곽'을 더하고, 끊긴 윤곽을 이은 뒤 안쪽 구멍을 메움.
    A 보다 줄어드는 곳은 없음 (원래 잘 따진 곳은 그대로). 맥 retouch.swift --clear 와 같은 방식"""
    H, W = A.shape; k = max(H, W)
    b = max(4, int(k * 0.02))
    border = np.concatenate([I[:b].reshape(-1, 3), I[-b:].reshape(-1, 3), I[:, :b].reshape(-1, 3), I[:, -b:].reshape(-1, 3)])
    diff = np.abs(I.astype(np.float32) - np.median(border, 0)).max(2)
    g = cv2.GaussianBlur(cv2.cvtColor(I, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), max(1, k / 1500))
    grad = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)) / 4
    cand = ((A > 128) | (diff > 30) | (grad > 2.5)).astype(np.uint8)
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))   # 점 같은 잡티 빼기
    r = max(3, int(k / 60)); ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    ff = np.pad(cv2.dilate(cand, ker), 1)   # 끊긴 윤곽 잇기 → 바깥(테두리에서 닿는 곳)만 배경
    cv2.floodFill(ff, np.zeros((ff.shape[0] + 2, ff.shape[1] + 2), np.uint8), (0, 0), 2)
    filled = cv2.erode((ff[1:-1, 1:-1] != 2).astype(np.uint8), ker)
    n, lab, st, _ = cv2.connectedComponentsWithStats(filled)
    keep = np.zeros_like(filled)
    if n > 1:
        big = st[1:, cv2.CC_STAT_AREA].max(); seed = A > 128
        for i in range(1, n):   # 작은 조각은 버리고, 기본 누끼와 닿거나 가장 큰 덩어리만
            if st[i, cv2.CC_STAT_AREA] < H * W * 0.002: continue
            if st[i, cv2.CC_STAT_AREA] == big or (seed & (lab == i)).any(): keep[lab == i] = 1
    # 새로 더하는 곳 중 얇은 띠(제품 밑 바닥 그림자 = 흰·회색 테두리)는 버리고 넓은 덩어리(빠진 투명 부분)만
    seed = (A > 128).astype(np.uint8)
    add = cv2.morphologyEx(keep & (1 - seed), cv2.MORPH_OPEN, ker)
    n, lab, st, _ = cv2.connectedComponentsWithStats(add)   # 남은 것 중 작은 조각(그림자 끝)도 버림
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < H * W * 0.005: add[lab == i] = 0
    keep = add | seed
    e = max(1, int(k / 1400))   # 기본 누끼처럼 살짝 안쪽 + 아주 살짝 부드럽게 (흰 테두리 안 생기게)
    keep = cv2.erode(keep, np.ones((2 * e + 1, 2 * e + 1), np.uint8))
    soft = cv2.GaussianBlur(keep.astype(np.float32), (0, 0), max(0.6, e * 0.4))
    return np.maximum(A, (soft * 255).astype(np.uint8))

def cutout(src, outdir, clear=False):
    """보정본 한 장에서 누끼(투명 PNG) — 제품 둘레만 2% 여유 두고 잘라 냄. 누끼.png, 누끼-web.png. clear=투명 재질"""
    global _rembg
    from rembg import remove, new_session
    with _lock:
        if _rembg is None: _rembg = new_session("isnet-general-use")
    os.makedirs(outdir, exist_ok=True)
    im = Image.open(src).convert("RGB")
    rgba = remove(im, session=_rembg, post_process_mask=True)
    a = np.array(rgba)
    a[:, :, :3] = np.array(im)   # 색은 보정본 그대로 (rembg는 투명한 곳 색을 지워 둠)
    alpha = a[:, :, 3]
    if clear: alpha = a[:, :, 3] = clear_mask(np.array(im), alpha)
    # 흰 라벨·반사처럼 배경과 비슷한 안쪽이 반투명으로 뚫리는 것 막기: 제품 바깥 윤곽 안쪽은 꽉 채움 (테두리 부드러움만 남김)
    solid0 = (alpha > 128).astype(np.uint8)
    cnts, _ = cv2.findContours(solid0, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if cnts:
        big = max(cv2.contourArea(c) for c in cnts)
        fill = np.zeros_like(solid0)
        cv2.drawContours(fill, [c for c in cnts if cv2.contourArea(c) > big * 0.02], -1, 1, thickness=-1)
        r = max(2, int(max(alpha.shape) / 600))
        inner = cv2.erode(fill, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
        alpha = np.maximum(alpha, inner * 255).astype(np.uint8)
        alpha[cv2.dilate(fill, np.ones((3, 3), np.uint8)) == 0] = 0   # 윤곽 밖 잔여물 지우기
        a[:, :, 3] = alpha
    # 경계 정리: 반투명 테두리 픽셀의 색을 안쪽 제품 색으로 (옛 흰 배경이 테두리에 묻어나는 것 줄이기)
    solid = (alpha > 240).astype(np.uint8)
    if solid.any():
        edge = (alpha > 0) & (alpha <= 240)
        if edge.any():
            blur = cv2.GaussianBlur(a[:, :, :3].astype(np.float32) * solid[:, :, None], (0, 0), 3)
            wsum = cv2.GaussianBlur(solid.astype(np.float32), (0, 0), 3)[:, :, None]
            fill = np.where(wsum > 0.05, blur / np.maximum(wsum, 1e-3), a[:, :, :3])
            a[:, :, :3][edge] = fill[edge].clip(0, 255).astype(np.uint8)
    ys, xs = np.where(alpha > 8)
    if not len(xs): print("누끼 영역이 비었어요"); return False
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    pad = int(max(x1 - x0, y1 - y0) * 0.02)
    H, W = alpha.shape
    a = a[max(0, y0 - pad):min(H, y1 + pad + 1), max(0, x0 - pad):min(W, x1 + pad + 1)]
    out = Image.fromarray(a, "RGBA"); out.save(os.path.join(outdir, "누끼.png"))
    import json   # 보정본에서 잘라 낸 자리 (강도 막대가 씀, 맥 retouch 의 report.json 과 같은 모양)
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump({"cutout": {"size": [int(a.shape[1]), int(a.shape[0])], "offset": [int(max(0, x0 - pad)), int(max(0, y0 - pad))]}}, f)
    web = out.copy(); web.thumbnail((1400, 1400), Image.LANCZOS); web.save(os.path.join(outdir, "누끼-web.png"))
    print("누끼:", out.size)
    return True


# ---------- 보정 강도 막대 (맥 bin/strength 와 같은 일) ----------
def _edge_score(R, img, m):
    """제품 안(m)에서 두 사진 윤곽선이 얼마나 같은 자리에 있는지 (1에 가까울수록 잘 겹침)"""
    k = 400 / max(R.shape[:2]); sz = (max(1, int(R.shape[1] * k)), max(1, int(R.shape[0] * k)))
    def e(x):
        g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(x, sz, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 1.0)
        return cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=1), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=1))
    mm = cv2.resize(m, sz, interpolation=cv2.INTER_AREA) > 200
    a, b = e(R)[mm].astype(np.float64), e(img)[mm].astype(np.float64)
    d = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / d) if d > 0 else 0.0

def _full_alpha(R, cut_path, ox, oy):
    c = np.array(Image.open(cut_path).convert("RGBA"))
    m = np.zeros(R.shape[:2], np.uint8); h, w = c.shape[:2]
    m[oy:oy + h, ox:ox + w] = c[:h, :w, 3][:m.shape[0] - oy, :m.shape[1] - ox]
    return m, c

def strength_prep(ret, orig, cut_path, ox, oy, out):
    """원본을 보정본 위치에 맞춰 겹친 '원본맞춤'(모양은 보정본, 안은 원본 색·빛)을 out(.jpg)과 out-web.jpg 로. 반환 {ok, score, how}"""
    global _rembg
    R = load(ret); O = load(orig); H, W = R.shape[:2]
    m, _ = _full_alpha(R, cut_path, ox, oy)
    ys, xs = np.where(m > 128)
    if not len(xs): return {"ok": False, "error": "누끼가 비었어요"}
    Rb = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    # 1. 원본 제품 상자 (rembg, 작게 줄여서)
    from rembg import remove, new_session
    with _lock:
        if _rembg is None: _rembg = new_session("isnet-general-use")
    k0 = min(1.0, 1024 / max(O.shape[:2]))
    small = cv2.resize(O, (int(O.shape[1] * k0), int(O.shape[0] * k0)), interpolation=cv2.INTER_AREA)
    oa = np.array(remove(Image.fromarray(small), session=_rembg, only_mask=True, post_process_mask=True))
    n, lab, st, _ = cv2.connectedComponentsWithStats((oa > 128).astype(np.uint8))
    if n < 2: return {"ok": False, "error": "원본에서 제품을 못 찾음"}
    c = lab[lab.shape[0] // 2, lab.shape[1] // 2]
    if c == 0: c = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = st[c, :4] / k0
    # 원본 자기 테두리로 딴 원본 누끼 (AI 누끼 모양으로 자르면 회색 테두리가 남거나 잘렸음, 2026-12-01)
    oam = cv2.resize(np.where(lab == c, oa, 0).astype(np.uint8), (O.shape[1], O.shape[0]), interpolation=cv2.INTER_LINEAR)
    fr = max(2, int(max(O.shape[:2]) * 0.006))   # 가장자리를 살짝 안으로 줄이고 부드럽게: 원본↔보정본 틈이 칼같이 보이지 않게
    oam = cv2.GaussianBlur(cv2.erode(oam, np.ones((fr, fr), np.uint8)), (0, 0), fr)
    OA = np.dstack([O, oam])
    # 2. 대충 맞춤: 원본 제품 상자 → 보정본 제품 상자
    A = np.float64([[(Rb[2] - Rb[0]) / w, 0, Rb[0] - x * (Rb[2] - Rb[0]) / w], [0, (Rb[3] - Rb[1]) / h, Rb[1] - y * (Rb[3] - Rb[1]) / h], [0, 0, 1]])
    def over(rgba, bg):   # 투명 배경 원본 누끼를 bg 위에
        al = rgba[:, :, 3:4].astype(np.float32) / 255
        return (rgba[:, :, :3].astype(np.float32) * al + bg.astype(np.float32) * (1 - al)).round().astype(np.uint8)
    bestA = cv2.warpPerspective(OA, A, (W, H), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    best = over(bestA, R)
    score, how = _edge_score(R, best, m), "box"
    # 3. 정밀 맞춤 (SIFT + 호모그래피, 작게 줄여서). 두 가지를 해 보고 점수 높은 쪽:
    #    ① 대충 맞춘 원본 ↔ 보정본 (몇 번 되풀이)  ② 원본 사진 통째 ↔ 보정본 (대충 맞춤이 크게 틀렸을 때, 예: 투명 봉지 쥐포)
    k = 1024 / max(H, W); sz = (int(W * k), int(H * k))
    g1 = cv2.cvtColor(cv2.resize(R, sz, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
    ms = cv2.resize(m, sz, interpolation=cv2.INTER_NEAREST)
    sift = cv2.SIFT_create(nfeatures=4000)
    k2, d2 = sift.detectAndCompute(g1, ms)
    pc = np.float32([[Rb[0], Rb[1]], [Rb[2], Rb[1]], [Rb[0], Rb[3]], [Rb[2], Rb[3]]]).reshape(-1, 1, 2)
    def homog(gimg, kk, mask=None):
        """gimg(kk배 줄인 그림) → 보정본(k배) 호모그래피를 원래 크기 좌표로. 못 찾으면 None"""
        k1, d1 = sift.detectAndCompute(gimg, mask)
        if d1 is None or d2 is None or len(k1) < 12 or len(k2) < 12: return None
        good = [p for p, q in (t for t in cv2.BFMatcher(cv2.NORM_L2).knnMatch(d1, d2, k=2) if len(t) == 2) if p.distance < 0.75 * q.distance]
        if len(good) < 12: return None
        M, inl = cv2.findHomography(np.float32([k1[g.queryIdx].pt for g in good]), np.float32([k2[g.trainIdx].pt for g in good]), cv2.RANSAC, 3.0)
        if M is None or inl is None or inl.sum() < 12: return None
        return np.linalg.inv(np.diag([k, k, 1.0])) @ M @ np.diag([kk, kk, 1.0])
    def try_full(Mfull):
        nonlocal best, bestA, score, how
        candA = cv2.warpPerspective(OA, Mfull, (W, H), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
        cand = over(candA, R); sc = _edge_score(R, cand, m)
        if sc > score + 0.002: best, bestA, score, how = cand, candA, sc, "homography"; return True
        return False
    Acur = A
    for _ in range(3):   # ①
        Mf = homog(cv2.cvtColor(cv2.resize(best, sz, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY), k, ms)
        if Mf is None or np.abs(cv2.perspectiveTransform(pc, Mf) - pc).max() > 0.12 * max(Rb[2] - Rb[0], Rb[3] - Rb[1]): break
        if not try_full(Mf @ Acur): break
        Acur = Mf @ Acur
    ko = 1024 / max(O.shape[:2])   # ②
    Md = homog(cv2.cvtColor(cv2.resize(O, (int(O.shape[1] * ko), int(O.shape[0] * ko)), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY), ko)
    if Md is not None:
        pa = cv2.perspectiveTransform(np.float32([[0, 0], [O.shape[1], 0], [O.shape[1], O.shape[0]], [0, O.shape[0]]]).reshape(-1, 1, 2), Md)
        if cv2.isContourConvex(pa.astype(np.float32)) and 0.05 < cv2.contourArea(pa) / (W * H) < 50: try_full(Md)
    # 4. 부분별로 조금씩 밀어 맞춤 (광학 흐름 → 부드럽게 → 원본을 픽셀마다 옮김)
    g2 = cv2.cvtColor(cv2.resize(best, sz, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
    flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM).calc(g1, g2, None)   # 보정본 픽셀 → 원본맞춤에서 같은 곳
    r = max(2, sz[0] // 50) * 2 + 1   # 크게 흐려서 큰 움직임만 (작게 흐리면 글자 하나가 휘어 H가 K처럼 보였음)
    for _ in range(2): flow = cv2.blur(flow, (r, r))
    lim = max(sz) * 0.04; flow = np.clip(flow, -lim, lim)
    # 테두리(보정본 누끼 가장자리) 근처는 덜 밀기: 원본 병 어깨 등이 울퉁불퉁해지던 것 막기
    dist = cv2.distanceTransform((ms > 128).astype(np.uint8), cv2.DIST_L2, 5)
    flow *= np.clip(dist / (max(sz) * 0.02), 0, 1)[:, :, None]
    fu = cv2.resize(flow[:, :, 0], (W, H)) / k; fv = cv2.resize(flow[:, :, 1], (W, H)) / k
    gx, gy = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    candA = cv2.remap(bestA, gx + fu, gy + fv, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    cand = over(candA, R)
    sc = _edge_score(R, cand, m)
    if sc > score + 0.01: bestA, score, how = candA, sc, "flow"
    # 5. 모양은 AI 보정본 그대로(누끼 모양), 그 안은 원본 색·빛 (원본 배경은 원본 누끼로 빼고, 틈은 보정본으로)
    #    → 강도 막대는 모양이 아니라 느낌(색·빛·질감)만 바꿈. 모양이 다른 두 장을 섞으면 겹쳐 보여서 (2026-12-01)
    af = (m.astype(np.float32) / 255)[:, :, None]
    mixed = (over(bestA, R).astype(np.float32) * af + R.astype(np.float32) * (1 - af)).round().clip(0, 255).astype(np.uint8)
    mixed = _soft_orig(R, mixed)
    im = Image.fromarray(mixed); im.save(out, quality=92)
    web = im.copy(); web.thumbnail((1400, 1400), Image.LANCZOS); web.save(os.path.splitext(out)[0] + "-web.jpg", quality=85)
    return {"ok": True, "score": round(score, 3), "how": how}

def _soft_orig(R, A):
    """글씨가 겹쳐 보이지 않게 (2026-12-01 망고, 맥 strength.swift 8번과 같은 방식):
    보정본 R + (원본맞춤 A - R)의 차이 중 글씨·윤곽 둘레와 글씨 가까이 큰 차이는 빼고 부드럽게 메운 것.
    → 글씨·윤곽은 늘 AI 것, 구김·빛 반사·색만 원본 쪽"""
    r = R.astype(np.float32) / 255; m = A.astype(np.float32) / 255
    h, w = r.shape[:2]; ks = max(h, w) / 1254
    ss = lambda x, a, b: (lambda t: t * t * (3 - 2 * t))(np.clip((x - a) / (b - a), 0, 1))
    def zone(img, rad):
        gx = cv2.Sobel(img, cv2.CV_32F, 1, 0, ksize=3); gy = cv2.Sobel(img, cv2.CV_32F, 0, 1, ksize=3)
        e = np.sqrt(gx * gx + gy * gy).max(axis=2) / 2
        k = max(1, int(round(rad * ks)))
        return cv2.dilate(e, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
    d = np.clip(m - r, -0.4, 0.4); amag = np.abs(d).max(axis=2)
    e = np.maximum(zone(r, 3), zone(m, 3))
    wt = (1 - ss(e, 0.15, 0.45)) * (1 - ss(zone(r, 12), 0.15, 0.45) * ss(amag, 0.12, 0.25))
    dw = d * wt[..., None]
    def fill(sg):   # 넓이 sg 로 메운 차이와 그 믿음 정도
        bd = cv2.GaussianBlur(dw, (0, 0), sg * ks, borderType=cv2.BORDER_REPLICATE)
        bw = cv2.GaussianBlur(wt, (0, 0), sg * ks, borderType=cv2.BORDER_REPLICATE)
        return bd / np.maximum(bw, 5e-4)[..., None], bw[..., None]
    # 빈 곳(글씨 둘레)은 가까운 값부터, 모자라면 점점 넓게(3·12·40) → 라벨 색이 크게 다를 때 글씨 둘레 테두리가 안 생김
    (d1, w1), (d2, w2), (d3, w3) = fill(3), fill(12), fill(40)
    c1, c2 = ss(w1, 0.05, 0.35), ss(w2, 0.05, 0.35)
    D = (d3 * ss(w3, 0.0, 0.05)) * (1 - c2) + d2 * c2
    D = D * (1 - c1) + d1 * c1
    return (np.clip(r + D, 0, 1) * 255).round().astype(np.uint8)

def strength_mix(ret, mixed, cut_path, ox, oy, s, out_ret, out_cut):
    """강도 s(0~100, 100 = AI 보정 그대로)대로 섞은 보정본·누끼 저장"""
    t = max(0.0, min(1.0, float(s) / 100))
    R = load(ret).astype(np.float32); M = load(mixed).astype(np.float32)
    B = (M * (1 - t) + R * t).round().clip(0, 255).astype(np.uint8)
    Image.fromarray(B).save(out_ret)
    c = np.array(Image.open(cut_path).convert("RGBA")); h, w = c.shape[:2]
    mc = M[oy:oy + h, ox:ox + w]
    rgb = (mc * (1 - t) + c[:mc.shape[0], :mc.shape[1], :3].astype(np.float32) * t).round().clip(0, 255).astype(np.uint8)
    o = c.copy(); o[:mc.shape[0], :mc.shape[1], :3] = rgb
    Image.fromarray(o, "RGBA").save(out_cut)
    return {"ok": True}
