// 보정 강도 막대용 도구 (맥 내장 Core Image·Vision만 씀)
//  prep: 원본 사진을 AI 보정본 위치에 맞춰 겹친 뒤 "원본맞춤"을 만든다: 글씨·윤곽은 보정본 그대로, 구김·빛 반사·색만 원본 쪽 (섞어도 글씨가 겹치지 않음)
//        1) 원본에서 제품 위치(Vision 전경) → 보정본 제품 위치(누끼 영역)로 크기·자리 맞춤  2) 이미지 맞춤(호모그래피)으로 정밀 보정
//        끝에 겹침 점수(두 사진 윤곽선이 얼마나 겹치는지, 0~1)를 JSON 한 줄로 출력
//  mix : 원본맞춤과 보정본을 강도(0~100, 100 = AI 보정 그대로)대로 섞어 보정본·누끼를 저장
// 사용법: strength prep <보정.png> <원본> <누끼.png> <ox> <oy> <out.jpg>
//         strength mix  <보정.png> <원본맞춤.jpg> <누끼.png> <ox> <oy> <강도> <보정out.png> <누끼out.png>
//   ox oy = 누끼.png 가 보정본에서 잘려 나온 왼쪽 위 자리 (보정본 픽셀, 위가 0)
import Foundation; import Vision; import CoreImage; import simd

let a = CommandLine.arguments
func fail(_ m: String) -> Never { print("{\"ok\": false, \"error\": \"\(m)\"}"); exit(1) }
guard a.count >= 7 else { fail("사용법: strength prep|mix ...") }
let cs = CGColorSpace(name: CGColorSpace.sRGB)!
let ctx = CIContext(options: [.workingColorSpace: cs, .outputColorSpace: cs])
func load(_ p: String) -> CIImage {
    guard let i = CIImage(contentsOf: URL(fileURLWithPath: p), options: [.applyOrientationProperty: true]) else { fail("못 읽음: \(p)") }
    return i.transformed(by: CGAffineTransform(translationX: -i.extent.minX, y: -i.extent.minY))
}
let R = load(a[2]); let full = R.extent; let W = full.width, H = full.height
let cut = load(a[4]); let ox = CGFloat(Double(a[5]) ?? 0), oy = CGFloat(Double(a[6]) ?? 0)
// 누끼를 보정본 자리에 (CoreImage는 아래가 0)
let cutRect = CGRect(x: ox, y: H - oy - cut.extent.height, width: cut.extent.width, height: cut.extent.height)
let cutPlaced = cut.transformed(by: CGAffineTransform(translationX: cutRect.minX, y: cutRect.minY))
func lz(_ i: CIImage, _ s: CGFloat) -> CIImage { i.applyingFilter("CILanczosScaleTransform", parameters: ["inputScale": s, "inputAspectRatio": 1]) }
func gray(_ i: CIImage, _ w: Int, _ h: Int) -> [Float] {   // 흑백 픽셀 (위가 0 아님: CoreImage 순서 그대로, 비교용이라 상관없음)
    var b = [UInt8](repeating: 0, count: w * h * 4)
    ctx.render(i, toBitmap: &b, rowBytes: w * 4, bounds: CGRect(x: 0, y: 0, width: w, height: h), format: .RGBA8, colorSpace: cs)
    return (0..<(w * h)).map { Float(b[$0 * 4]) * 0.299 + Float(b[$0 * 4 + 1]) * 0.587 + Float(b[$0 * 4 + 2]) * 0.114 }
}
func alphaBuf(_ i: CIImage, _ w: Int, _ h: Int) -> [UInt8] {
    var b = [UInt8](repeating: 0, count: w * h * 4)
    ctx.render(i, toBitmap: &b, rowBytes: w * 4, bounds: CGRect(x: 0, y: 0, width: w, height: h), format: .RGBA8, colorSpace: cs)
    return (0..<(w * h)).map { b[$0 * 4 + 3] }
}

if a[1] == "mix" {
    guard a.count >= 10 else { fail("사용법") }
    let M = load(a[3]); let t = max(0, min(1, (Double(a[7]) ?? 100) / 100))
    let B = M.applyingFilter("CIDissolveTransition", parameters: ["inputTargetImage": R, "inputTime": t]).cropped(to: full)
    try ctx.writePNGRepresentation(of: B, to: URL(fileURLWithPath: a[8]), format: .RGBA8, colorSpace: cs)
    // 누끼: 원본맞춤을 누끼 자리에서 잘라 누끼 모양으로 → 누끼와 섞음 (강도 100이면 누끼 그대로)
    let mc = M.cropped(to: cutRect).transformed(by: CGAffineTransform(translationX: -cutRect.minX, y: -cutRect.minY))
        .applyingFilter("CIBlendWithAlphaMask", parameters: ["inputBackgroundImage": CIImage.empty(), "inputMaskImage": cut])
    let C = mc.applyingFilter("CIDissolveTransition", parameters: ["inputTargetImage": cut, "inputTime": t]).cropped(to: cut.extent)
    try ctx.writePNGRepresentation(of: C, to: URL(fileURLWithPath: a[9]), format: .RGBA8, colorSpace: cs)
    print("{\"ok\": true}"); exit(0)
}

guard a[1] == "prep", a.count >= 8 else { fail("사용법") }
let O = load(a[3])

// 1. 보정본 제품 상자 = 누끼에서 불투명한 곳
let cw = Int(cut.extent.width), ch = Int(cut.extent.height)
let ca = alphaBuf(cut, cw, ch)
var rx0 = cw, rx1 = -1, ry0 = ch, ry1 = -1
for y in 0..<ch { for x in 0..<cw where ca[y * cw + x] > 128 { rx0 = min(rx0, x); rx1 = max(rx1, x); ry0 = min(ry0, y); ry1 = max(ry1, y) } }
if rx1 < 0 { fail("누끼가 비었어요") }
// render 버퍼는 위가 0 → CoreImage 좌표로
let Rb = CGRect(x: cutRect.minX + CGFloat(rx0), y: cutRect.minY + CGFloat(ch - 1 - ry1), width: CGFloat(rx1 - rx0 + 1), height: CGFloat(ry1 - ry0 + 1))

// 2. 원본 제품 상자 = Vision 전경 중 가운데에 있는(없으면 가장 큰) 것
let vreq = VNGenerateForegroundInstanceMaskRequest()
let vh = VNImageRequestHandler(ciImage: O)
do { try vh.perform([vreq]) } catch { fail("원본에서 제품을 못 찾음") }
guard let obs = vreq.results?.first, !obs.allInstances.isEmpty else { fail("원본에서 제품을 못 찾음") }
let inst = obs.instanceMask
CVPixelBufferLockBaseAddress(inst, .readOnly)
let mw = CVPixelBufferGetWidth(inst), mh = CVPixelBufferGetHeight(inst), rb = CVPixelBufferGetBytesPerRow(inst)
let mp = CVPixelBufferGetBaseAddress(inst)!.assumingMemoryBound(to: UInt8.self)
var area = [Int: Int](), box = [Int: (Int, Int, Int, Int)]()
for y in 0..<mh { for x in 0..<mw {
    let l = Int(mp[y * rb + x]); if l == 0 { continue }
    area[l, default: 0] += 1
    let b = box[l] ?? (x, y, x, y); box[l] = (min(b.0, x), min(b.1, y), max(b.2, x), max(b.3, y))
} }
let centerL = Int(mp[(mh / 2) * rb + mw / 2])
CVPixelBufferUnlockBaseAddress(inst, .readOnly)
let pickL = centerL != 0 ? centerL : (area.max { $0.value < $1.value }?.key ?? 0)
guard let ob = box[pickL] else { fail("원본에서 제품을 못 찾음") }
let ks = O.extent.width / CGFloat(mw), kt = O.extent.height / CGFloat(mh)
let Ob = CGRect(x: CGFloat(ob.0) * ks, y: O.extent.height - CGFloat(ob.3 + 1) * kt, width: CGFloat(ob.2 - ob.0 + 1) * ks, height: CGFloat(ob.3 - ob.1 + 1) * kt)

// 원본 자기 테두리로 딴 원본 누끼 (AI 누끼 모양으로 자르면 모양이 달라 회색 테두리가 남거나 병이 잘렸음, 2026-12-01)
guard let omBuf = try? obs.generateScaledMaskForImage(forInstances: IndexSet(integer: pickL), from: vh) else { fail("원본 누끼를 못 만듦") }
var om = CIImage(cvPixelBuffer: omBuf)
om = om.transformed(by: CGAffineTransform(scaleX: O.extent.width / om.extent.width, y: O.extent.height / om.extent.height))
let fr = max(2, Double(max(O.extent.width, O.extent.height)) * 0.006)   // 가장자리를 살짝 안으로 줄이고 부드럽게 (원본↔보정본 틈이 칼같이 보이지 않게)
om = om.clampedToExtent().applyingFilter("CIMorphologyMinimum", parameters: ["inputRadius": fr / 2]).applyingFilter("CIGaussianBlur", parameters: ["inputRadius": fr]).cropped(to: O.extent)
let Oa = O.applyingFilter("CIBlendWithMask", parameters: ["inputBackgroundImage": CIImage.empty(), "inputMaskImage": om]).cropped(to: O.extent)

// 3. 대충 맞춤: 원본 제품 상자 → 보정본 제품 상자 (맞춤 계산은 배경까지 있는 원본으로, 결과는 원본 누끼로)
let T = CGAffineTransform(translationX: -Ob.minX, y: -Ob.minY)
    .concatenating(CGAffineTransform(scaleX: Rb.width / Ob.width, y: Rb.height / Ob.height))
    .concatenating(CGAffineTransform(translationX: Rb.minX, y: Rb.minY))
let coarse = O.transformed(by: T).cropped(to: full)
let coarseA = Oa.transformed(by: T).cropped(to: full)

let k = 1024 / max(W, H)
// 5. 겹침 점수: 제품 안에서 두 사진 윤곽선(밝기 변화)이 얼마나 같은 자리에 있는지 (1에 가까울수록 잘 겹침)
let sk = 400 / max(W, H), sw = Int(W * sk), sh = Int(H * sk)
let blur: (CIImage) -> CIImage = { $0.clampedToExtent().applyingFilter("CIGaussianBlur", parameters: ["inputRadius": 1.0]).cropped(to: CGRect(x: 0, y: 0, width: sw, height: sh)) }
let g1 = gray(blur(lz(R, sk)), sw, sh), am = alphaBuf(lz(cutPlaced, sk), sw, sh)
func scoreOf(_ img: CIImage) -> Double {
    let g2 = gray(blur(lz(img, sk)), sw, sh)
    var sab: Double = 0, saa: Double = 0, sbb: Double = 0
    for y in 1..<(sh - 1) { for x in 1..<(sw - 1) {
        let i = y * sw + x; if am[i] < 200 { continue }
        let e1 = Double(hypot(g1[i + 1] - g1[i - 1], g1[i + sw] - g1[i - sw])), e2 = Double(hypot(g2[i + 1] - g2[i - 1], g2[i + sw] - g2[i - sw]))
        sab += e1 * e2; saa += e1 * e1; sbb += e2 * e2
    } }
    return saa > 0 && sbb > 0 ? sab / (saa * sbb).squareRoot() : 0
}

// 4. 정밀 맞춤: 제품 둘레만 잘라 크게 보고 맞추기를 몇 번 되풀이 (점수가 오를 때만 받아들임)
//    처음엔 사진 전체로 맞췄는데 비스듬히 찍은 병(망고 스무디)은 잘 안 맞았음
let white = CIImage(color: .white).cropped(to: full)
var warped = coarse, warpedA = coarseA, refined = false
var curScore = scoreOf(warped.composited(over: R).cropped(to: full))
let Rp = Rb.insetBy(dx: -Rb.width * 0.05, dy: -Rb.height * 0.05).intersection(full)
// 맞춰 볼 영역 두 가지: 사진 전체 / 제품 둘레만 (사진마다 잘 맞는 쪽이 달랐음)
func register(_ area: CGRect) -> [String: Any]? {
    let kc = 1024 / max(area.width, area.height)
    func crop(_ i: CIImage) -> CIImage { lz(i.cropped(to: area).transformed(by: CGAffineTransform(translationX: -area.minX, y: -area.minY)), kc) }
    let req = VNHomographicImageRegistrationRequest(targetedCIImage: crop(warped.composited(over: white)))
    guard (try? VNImageRequestHandler(ciImage: crop(R)).perform([req])) != nil, let hob = req.results?.first as? VNImageHomographicAlignmentObservation else { return nil }
    let M = hob.warpTransform
    func map(_ p: CGPoint) -> CGPoint {
        let v = M * simd_float3(Float((p.x - area.minX) * kc), Float((p.y - area.minY) * kc), 1)
        return CGPoint(x: CGFloat(v.x / v.z) / kc + area.minX, y: CGFloat(v.y / v.z) / kc + area.minY)
    }
    let pc = [CGPoint(x: Rb.minX, y: Rb.minY), CGPoint(x: Rb.maxX, y: Rb.minY), CGPoint(x: Rb.minX, y: Rb.maxY), CGPoint(x: Rb.maxX, y: Rb.maxY)]
    let maxMove = pc.map { p -> CGFloat in let q = map(p); return hypot(q.x - p.x, q.y - p.y) }.max() ?? 0
    if maxMove > 0.12 * max(Rb.width, Rb.height) { return nil }   // 제품 모서리가 너무 많이 움직이면 잘못 맞춘 것
    let moved = [CGPoint(x: 0, y: 0), CGPoint(x: W, y: 0), CGPoint(x: 0, y: H), CGPoint(x: W, y: H)].map(map)
    return ["inputBottomLeft": CIVector(cgPoint: moved[0]), "inputBottomRight": CIVector(cgPoint: moved[1]),
            "inputTopLeft": CIVector(cgPoint: moved[2]), "inputTopRight": CIVector(cgPoint: moved[3])]
}
for _ in 0..<3 {
    var pick: ([String: Any], CIImage, Double)? = nil
    for area in [full, Rp] {
        guard let pp = register(area) else { continue }
        let w2 = warped.applyingFilter("CIPerspectiveTransform", parameters: pp).cropped(to: full)
        let sc = scoreOf(w2.composited(over: R).cropped(to: full))
        if sc > (pick?.2 ?? curScore + 0.002) { pick = (pp, w2, sc) }
    }
    guard let (pp, w2, sc) = pick else { break }
    warped = w2; warpedA = warpedA.applyingFilter("CIPerspectiveTransform", parameters: pp).cropped(to: full)
    curScore = sc; refined = true
}
var best = warped.composited(over: R).cropped(to: full), bestA = warpedA
var score = scoreOf(best), how = refined ? "homography" : "box"

// 6. 부분별로 조금씩 밀어 맞춤 (AI가 글씨·그림 자리를 살짝 옮긴 것 따라가기): Vision 광학 흐름 → 부드럽게 → 원본을 픽셀마다 옮김
let Wi = Int(W), Hi = Int(H)
var src = [UInt8](repeating: 0, count: Wi * Hi * 4)
ctx.render(bestA, toBitmap: &src, rowBytes: Wi * 4, bounds: full, format: .RGBA8, colorSpace: cs)
let freq = VNGenerateOpticalFlowRequest(targetedCIImage: lz(best, k))
freq.computationAccuracy = .high
freq.outputPixelFormat = kCVPixelFormatType_TwoComponent32Float
if (try? VNImageRequestHandler(ciImage: lz(R, k)).perform([freq])) != nil, let fo = freq.results?.first {
    let fb = fo.pixelBuffer
    CVPixelBufferLockBaseAddress(fb, .readOnly)
    let fw = CVPixelBufferGetWidth(fb), fh = CVPixelBufferGetHeight(fb), frb = CVPixelBufferGetBytesPerRow(fb) / 4
    let fp = CVPixelBufferGetBaseAddress(fb)!.assumingMemoryBound(to: Float.self)
    var U = [Float](repeating: 0, count: fw * fh), V = U
    for y in 0..<fh { for x in 0..<fw { U[y * fw + x] = fp[y * frb + x * 2]; V[y * fw + x] = fp[y * frb + x * 2 + 1] } }
    CVPixelBufferUnlockBaseAddress(fb, .readOnly)
    // 부드럽게 (상자 흐림 두 번): 잡음은 빼고 큰 움직임만
    func boxBlur(_ A: inout [Float], _ r: Int) {
        var T = A
        for y in 0..<fh { var acc: Float = 0; var n: Float = 0
            for x in -r..<fw { if x + r < fw { acc += A[y * fw + x + r]; n += 1 }; if x - r - 1 >= 0 { acc -= A[y * fw + x - r - 1]; n -= 1 }; if x >= 0 { T[y * fw + x] = acc / n } } }
        for x in 0..<fw { var acc: Float = 0; var n: Float = 0
            for y in -r..<fh { if y + r < fh { acc += T[(y + r) * fw + x]; n += 1 }; if y - r - 1 >= 0 { acc -= T[(y - r - 1) * fw + x]; n -= 1 }; if y >= 0 { A[y * fw + x] = acc / n } } }
    }
    let br = max(2, fw / 120)
    for _ in 0..<2 { boxBlur(&U, br); boxBlur(&V, br) }
    let lim = Float(max(fw, fh)) * 0.04   // 너무 큰 움직임은 잘라 냄
    for i in 0..<(fw * fh) { U[i] = max(-lim, min(lim, U[i])); V[i] = max(-lim, min(lim, V[i])) }
    let sx = Float(fw) / Float(Wi), sy = Float(fh) / Float(Hi)
    func sampleF(_ A: [Float], _ x: Float, _ y: Float) -> Float {
        let x0 = max(0, min(fw - 2, Int(x))), y0 = max(0, min(fh - 2, Int(y))); let dx = max(0, min(1, x - Float(x0))), dy = max(0, min(1, y - Float(y0)))
        let i = y0 * fw + x0
        return (A[i] * (1 - dx) + A[i + 1] * dx) * (1 - dy) + (A[i + fw] * (1 - dx) + A[i + fw + 1] * dx) * dy
    }
    for sign: Float in [1, -1] {
        var dst = [UInt8](repeating: 0, count: Wi * Hi * 4)
        for y in 0..<Hi { for x in 0..<Wi {
            let fx = Float(x) * sx, fy = Float(y) * sy
            let px = Float(x) + sign * sampleF(U, fx, fy) / sx, py = Float(y) + sign * sampleF(V, fx, fy) / sy
            let x0 = max(0, min(Wi - 2, Int(px))), y0 = max(0, min(Hi - 2, Int(py)))
            let dx = max(0, min(1, px - Float(x0))), dy = max(0, min(1, py - Float(y0)))
            let i00 = (y0 * Wi + x0) * 4, i10 = i00 + 4, i01 = i00 + Wi * 4, i11 = i01 + 4, o = (y * Wi + x) * 4
            for c in 0..<4 {
                let v = (Float(src[i00 + c]) * (1 - dx) + Float(src[i10 + c]) * dx) * (1 - dy) + (Float(src[i01 + c]) * (1 - dx) + Float(src[i11 + c]) * dx) * dy
                dst[o + c] = UInt8(max(0, min(255, v.rounded())))
            }
        } }
        let imgA = CIImage(bitmapData: Data(dst), bytesPerRow: Wi * 4, size: CGSize(width: Wi, height: Hi), format: .RGBA8, colorSpace: cs)
        let img = imgA.composited(over: R).cropped(to: full)
        let sc = scoreOf(img)
        if sc > score + 0.01 { best = img; bestA = imgA; score = sc; how = "flow" }
    }
}

// 7. 모양은 AI 보정본 그대로(누끼 모양), 그 안은 원본 색·빛 (원본 배경은 원본 누끼로 빼고, 원본이 못 덮은 틈은 보정본으로 채움)
//    → 강도 막대는 "모양"이 아니라 "느낌(색·빛·질감)"만 원본↔AI 로 바꿈. 모양이 다른 두 장을 섞으면 겹쳐 보여서 (2026-12-01)
let aligned = bestA.composited(over: R).applyingFilter("CIBlendWithAlphaMask", parameters: ["inputBackgroundImage": R, "inputMaskImage": cutPlaced]).cropped(to: full)
// 8. 글씨가 겹쳐 보이지 않게 (2026-12-01 망고): 원본을 통째로 쓰지 않고 "보정본 + 원본과의 차이(부드럽게)"로.
//    차이 D = 원본맞춤 - 보정본 중 글씨·윤곽 둘레(두 사진의 또렷한 경계 근처)는 빼고, 글씨 가까이의 큰 차이(어긋난 글씨)도 뺌.
//    나머지(구김·빛 반사·색)는 살려서 빈 곳은 주변 값으로 메움: blur(D·w)/blur(w) (가까운 곳부터 넓게). 글씨·윤곽은 늘 AI 것이라 섞어도 한 벌만 보임.
let sz = Double(max(W, H)) / 1254
func edgeZone(_ i: CIImage, _ r: Double) -> CIImage {
    i.applyingFilter("CIEdges", parameters: ["inputIntensity": 4.0]).cropped(to: full)
        .applyingFilter("CIMorphologyMaximum", parameters: ["inputRadius": max(1, r * sz)]).cropped(to: full)
}
let dk = CIColorKernel(source: "kernel vec4 f(__sample r, __sample m, __sample er, __sample em, __sample ew){ vec3 d = clamp(m.rgb - r.rgb, -0.4, 0.4); float a = max(max(abs(d.r),abs(d.g)),abs(d.b)); float e = max(max(er.r,max(er.g,er.b)), max(em.r,max(em.g,em.b))); float nearText = smoothstep(0.15, 0.45, max(ew.r,max(ew.g,ew.b))); float w = (1.0 - smoothstep(0.15, 0.45, e)) * (1.0 - nearText*smoothstep(0.12, 0.25, a)); return vec4(d*w*0.5+0.5*w, w); }")!
// 빈 곳(글씨 둘레)은 가까운 값부터, 모자라면 점점 넓게(3·12·40) 찾아 메움 → 라벨 색이 크게 다를 때 글씨 둘레 테두리가 안 생김
let ak = CIColorKernel(source: "kernel vec4 f(__sample r, __sample b1, __sample b2, __sample b3){ vec3 d1 = (b1.rgb - 0.5*b1.a)/max(0.5*b1.a, 0.0005); vec3 d2 = (b2.rgb - 0.5*b2.a)/max(0.5*b2.a, 0.0005); vec3 d3 = (b3.rgb - 0.5*b3.a)/max(0.5*b3.a, 0.0005); float c1 = smoothstep(0.05, 0.35, b1.a); float c2 = smoothstep(0.05, 0.35, b2.a); vec3 d = mix(mix(d3*smoothstep(0.0, 0.05, b3.a), d2, c2), d1, c1); return vec4(clamp(r.rgb + d,0.0,1.0),1.0); }")!
let dw = dk.apply(extent: full, arguments: [R, aligned, edgeZone(R, 3), edgeZone(aligned, 3), edgeZone(R, 12)])!
func bl(_ sg: Double) -> CIImage { dw.clampedToExtent().applyingGaussianBlur(sigma: sg * sz).cropped(to: full) }
let mixed = ak.apply(extent: full, arguments: [R, bl(3), bl(12), bl(40)])!
let q = [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: 0.92]
try ctx.writeJPEGRepresentation(of: mixed, to: URL(fileURLWithPath: a[7]), colorSpace: cs, options: q)
let wk = min(1, 1400 / max(W, H))
let webURL = URL(fileURLWithPath: (a[7] as NSString).deletingPathExtension + "-web.jpg")
try ctx.writeJPEGRepresentation(of: lz(mixed, wk), to: webURL, colorSpace: cs, options: [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: 0.85])
print(String(format: "{\"ok\": true, \"score\": %.3f, \"how\": \"%@\"}", score, how))
