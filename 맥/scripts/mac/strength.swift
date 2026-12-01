// 보정 강도 막대용 도구 (맥 내장 Core Image·Vision만 씀)
//  prep: 원본 사진을 AI 보정본 위치에 맞춰 겹친 "원본맞춤" 사진을 만든다 (배경은 보정본 흰 배경 그대로, 제품 부분만 원본)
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

// 3. 대충 맞춤: 원본 제품 상자 → 보정본 제품 상자
let coarse = O.transformed(by: CGAffineTransform(translationX: -Ob.minX, y: -Ob.minY)
    .concatenating(CGAffineTransform(scaleX: Rb.width / Ob.width, y: Rb.height / Ob.height))
    .concatenating(CGAffineTransform(translationX: Rb.minX, y: Rb.minY))).cropped(to: full)

// 4. 정밀 맞춤 (작게 줄여서 계산 → 원래 크기로)
let k = 1024 / max(W, H)
let req = VNHomographicImageRegistrationRequest(targetedCIImage: lz(coarse.composited(over: CIImage(color: .white).cropped(to: full)), k))
var warped = coarse, refined = false
if (try? VNImageRequestHandler(ciImage: lz(R, k)).perform([req])) != nil, let hob = req.results?.first as? VNImageHomographicAlignmentObservation {
    let M = hob.warpTransform
    func map(_ p: CGPoint) -> CGPoint {
        let v = M * simd_float3(Float(p.x * k), Float(p.y * k), 1)
        return CGPoint(x: CGFloat(v.x / v.z) / k, y: CGFloat(v.y / v.z) / k)
    }
    let cs4 = [CGPoint(x: 0, y: 0), CGPoint(x: W, y: 0), CGPoint(x: 0, y: H), CGPoint(x: W, y: H)]
    let moved = cs4.map(map)
    let pc = [CGPoint(x: Rb.minX, y: Rb.minY), CGPoint(x: Rb.maxX, y: Rb.minY), CGPoint(x: Rb.minX, y: Rb.maxY), CGPoint(x: Rb.maxX, y: Rb.maxY)]
    let maxMove = pc.map { p -> CGFloat in let q = map(p); return hypot(q.x - p.x, q.y - p.y) }.max() ?? 0
    if maxMove < 0.12 * max(Rb.width, Rb.height) {   // 제품 모서리가 너무 많이 움직이면 잘못 맞춘 것 → 대충 맞춤만 씀
        warped = coarse.applyingFilter("CIPerspectiveTransform", parameters: [
            "inputBottomLeft": CIVector(cgPoint: moved[0]), "inputBottomRight": CIVector(cgPoint: moved[1]),
            "inputTopLeft": CIVector(cgPoint: moved[2]), "inputTopRight": CIVector(cgPoint: moved[3])]).cropped(to: full)
        refined = true
    }
}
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
var best = warped.composited(over: R).cropped(to: full)
var score = scoreOf(best), how = refined ? "homography" : "box"

// 6. 부분별로 조금씩 밀어 맞춤 (AI가 글씨·그림 자리를 살짝 옮긴 것 따라가기): Vision 광학 흐름 → 부드럽게 → 원본을 픽셀마다 옮김
let Wi = Int(W), Hi = Int(H)
var src = [UInt8](repeating: 0, count: Wi * Hi * 4)
ctx.render(best, toBitmap: &src, rowBytes: Wi * 4, bounds: full, format: .RGBA8, colorSpace: cs)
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
        var dst = [UInt8](repeating: 255, count: Wi * Hi * 4)
        for y in 0..<Hi { for x in 0..<Wi {
            let fx = Float(x) * sx, fy = Float(y) * sy
            let px = Float(x) + sign * sampleF(U, fx, fy) / sx, py = Float(y) + sign * sampleF(V, fx, fy) / sy
            let x0 = max(0, min(Wi - 2, Int(px))), y0 = max(0, min(Hi - 2, Int(py)))
            let dx = max(0, min(1, px - Float(x0))), dy = max(0, min(1, py - Float(y0)))
            let i00 = (y0 * Wi + x0) * 4, i10 = i00 + 4, i01 = i00 + Wi * 4, i11 = i01 + 4, o = (y * Wi + x) * 4
            for c in 0..<3 {
                let v = (Float(src[i00 + c]) * (1 - dx) + Float(src[i10 + c]) * dx) * (1 - dy) + (Float(src[i01 + c]) * (1 - dx) + Float(src[i11 + c]) * dx) * dy
                dst[o + c] = UInt8(max(0, min(255, v.rounded())))
            }
        } }
        let img = CIImage(bitmapData: Data(dst), bytesPerRow: Wi * 4, size: CGSize(width: Wi, height: Hi), format: .RGBA8, colorSpace: cs)
        let sc = scoreOf(img)
        if sc > score + 0.01 { best = img; score = sc; how = "flow" }
    }
}

// 7. 제품 부분(누끼 모양)만 원본, 나머지는 보정본
let mixed = best.applyingFilter("CIBlendWithAlphaMask", parameters: ["inputBackgroundImage": R, "inputMaskImage": cutPlaced]).cropped(to: full)
let q = [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: 0.92]
try ctx.writeJPEGRepresentation(of: mixed, to: URL(fileURLWithPath: a[7]), colorSpace: cs, options: q)
let wk = min(1, 1400 / max(W, H))
let webURL = URL(fileURLWithPath: (a[7] as NSString).deletingPathExtension + "-web.jpg")
try ctx.writeJPEGRepresentation(of: lz(mixed, wk), to: webURL, colorSpace: cs, options: [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: 0.85])
print(String(format: "{\"ok\": true, \"score\": %.3f, \"how\": \"%@\"}", score, how))
