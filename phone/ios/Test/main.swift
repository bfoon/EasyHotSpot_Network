// The network half of the iPhone apps, on a Linux computer with Swift, against a running box that answers under a public address (see phone/README.md).
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
var M: [String: String] = [:], bad = 0
func yes(_ w: String, _ ok: Bool) { print((ok ? "ok   " : "BAD  ") + w); if !ok { bad += 1 }; fflush(stdout) }
// SHA-256, because Linux has no CryptoKit
func sha256(_ d: Data) -> String { let k: [UInt32] = (2...311).filter { n in !(2..<n).contains { $0 * $0 <= n && n % $0 == 0 } }.prefix(64).map { let c = pow(Double($0), 1.0 / 3); return UInt32((c - floor(c)) * 4294967296) }; var h: [UInt32] = [2, 3, 5, 7, 11, 13, 17, 19].map { let c = Double($0).squareRoot(); return UInt32((c - floor(c)) * 4294967296) }; var b = [UInt8](d); let n = UInt64(b.count) * 8; b.append(128); while b.count % 64 != 56 { b.append(0) }; for i in (0..<8).reversed() { b.append(UInt8(truncatingIfNeeded: n >> UInt64(i * 8))) }; func r(_ x: UInt32, _ n: UInt32) -> UInt32 { x >> n | x << (32 - n) }; var w = [UInt32](repeating: 0, count: 64); for o in stride(from: 0, to: b.count, by: 64) { for i in 0..<16 { w[i] = UInt32(b[o + i * 4]) << 24 | UInt32(b[o + i * 4 + 1]) << 16 | UInt32(b[o + i * 4 + 2]) << 8 | UInt32(b[o + i * 4 + 3]) }; for i in 16..<64 { let a = w[i - 15], c = w[i - 2]; w[i] = w[i - 16] &+ (r(a, 7) ^ r(a, 18) ^ a >> 3) &+ w[i - 7] &+ (r(c, 17) ^ r(c, 19) ^ c >> 10) }; var v = h; for i in 0..<64 { let e = v[4], a = v[0]; let t = v[7] &+ (r(e, 6) ^ r(e, 11) ^ r(e, 25)) &+ (e & v[5] ^ ~e & v[6]) &+ k[i] &+ w[i]; let u = (r(a, 2) ^ r(a, 13) ^ r(a, 22)) &+ (a & v[1] ^ a & v[2] ^ v[1] & v[2]); v = [t &+ u, v[0], v[1], v[2], v[3] &+ t, v[4], v[5], v[6]] }; for i in 0..<8 { h[i] = h[i] &+ v[i] } }; return h.map { String(format: "%08x", $0) }.joined() }
yes("the sum itself", sha256(Data("abc".utf8)) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
let a = CommandLine.arguments, n = Net(agent: "EHS-Photos/1.0 (iOS 18; Test phone)", get: { M[$0] ?? "" }, set: { M[$0] = $1 }); n.ear = { print("     line: \($0)") }
do {
    let m = try n.meet(a[1], fresh: false); print("    ", m); if m["door"] as? Bool == true { print("NUMBER", try n.knock("Awa's iPhone")); fflush(stdout); try n.knocked(); yes("let in", !(M["door"] ?? "").isEmpty) }
    do { try n.login(a[2], "not this one"); yes("a wrong password is refused", false) } catch { yes("a wrong password is refused: \(error.localizedDescription)", true) }
    try n.login(a[2], a[3]); yes("signed in as \(M["user"] ?? "")", n.isIn); yes("a cookie for the door", n.allCookies().contains { $0.0 == "__Host-ehs_door" })
    let bs = try Net.ok(n.call("POST", "/api/v1/pocket/phone", ["name": "Test iPhone", "device": "swift"])).json["backup"] as! Dict
    let big = Data((0..<5_000_000).map { _ in UInt8.random(in: 0...255) }), f = FileManager.default.temporaryDirectory.appendingPathComponent("big.bin"); try big.write(to: f); var breaks = 2, sum = sha256(big); let t = Int(Date().timeIntervalSince1970)
    let r = try n.put(f, ["backup": bs["id"]!, "key": "a|\(t)", "name": "s\(t).bin", "rel": "2027/2027-01", "sha256": sum]) { if $0 > 2_000_000 && breaks > 0 { breaks -= 1; throw URLError(.networkConnectionLost) } }; yes("5 MB arrive, over a line that broke twice", whole(r["size"]) == 5_000_000 && breaks == 0)
    let k = try Net.ok(n.call("POST", "/api/v1/pocket/known", ["backup": bs["id"]!, "items": [["key": "b|2", "sha": sum, "size": big.count]]])).json["have"] as! Dict; yes("the same again costs nothing", k["b|2"] as? String == r["id"] as? String); sum = ""
    let w = DispatchSemaphore(value: 0); var got = Data(), st = 0; _ = try n.stream("/api/v1/files/files/\(r["id"]!)/content", range: "bytes=100-199", head: { st = $0.statusCode }, data: { got.append($0) }, end: { _ in w.signal() }); w.wait(); yes("a part of it: \(st)", st == 206 && got == big[100..<200])
    let o = Net(agent: "x", get: { ["away": "https://kairaba.taptap.test:1", "door": "x", "user": "a", "c.ehs_session": "b"][$0] ?? "" }, set: { _, _ in }); do { _ = try o.call("GET", "/x"); yes("nobody there", false) } catch { yes("nobody there: \(error.localizedDescription)", (error as? Fault)?.off == true) }
    n.leave(); yes("signed out: nothing is left", !n.isIn && (M["door"] ?? "").isEmpty)
} catch { print("BAD ", error.localizedDescription, error); bad += 1 }
print(bad == 0 ? "ALL GOOD" : "\(bad) BAD"); exit(Int32(bad))
