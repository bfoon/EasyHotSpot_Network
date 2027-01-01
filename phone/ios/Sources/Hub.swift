import CryptoKit
import Foundation
import LocalAuthentication
import Network
import Security
import UIKit
import UserNotifications

func sha256(_ d: Data) -> String { SHA256.hash(data: d).map { String(format: "%02x", $0) }.joined() }
func sha256(file: URL) throws -> (String, Int64) { let f = try FileHandle(forReadingFrom: file); defer { try? f.close() }; var h = SHA256(), n: Int64 = 0; while let d = try f.read(upToCount: 1 << 20), !d.isEmpty { h.update(data: d); n += Int64(d.count) }; return (h.finalize().map { String(format: "%02x", $0) }.joined(), n) }
func main(_ f: @escaping () -> Void) { Thread.isMainThread ? f() : DispatchQueue.main.async(execute: f) }
func onMain<T>(_ f: () -> T) -> T { Thread.isMainThread ? f() : DispatchQueue.main.sync(execute: f) }

/// One for the whole app: what is remembered, the way to the box, and who listens.
final class Hub {
    static let one = Hub()
    let app = Bundle.main.object(forInfoDictionaryKey: "EHSApp") as? String ?? "files", plain = UserDefaults.standard, fm = FileManager.default
    private(set) var net: Net!
    weak var page: Main?
    private let lock = NSRecursiveLock()
    private var open: [String: String] = [:]
    private let path = NWPathMonitor()
    private(set) var dear = false, wifi = false
    private init() {
        let v = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0", n = ["photos": "EHS-Photos", "protect": "EasyProtect", "chat": "EHS-Chat", "meet": "EHS-Meeting-Notes"][app] ?? "EHS-Files"
        net = Net(agent: "\(n)/\(v) (iOS \(UIDevice.current.systemVersion); \(UIDevice.current.model))", get: { [unowned self] in self.secret("n." + $0) }, set: { [unowned self] in self.secret("n." + $0, $1) }); net.ear = { [unowned self] l in self.tell("line", ["line": l]) }
        path.pathUpdateHandler = { [unowned self] p in self.dear = p.isExpensive || p.isConstrained; self.wifi = p.usesInterfaceType(.wifi); self.net.again(); if self.app == "chat" { Ears.one.again() }; DispatchQueue.global().asyncAfter(deadline: .now() + 1.2) { if self.net.isIn && self.page != nil { _ = try? self.net.base(); if self.net.line != "near" && self.wifi { Seek.go() } } } }; path.start(queue: .global())
    }
    func tell(_ name: String, _ v: Dict) { main { self.page?.told(name, v) } }

    // MARK: secrets, in the keychain of this iPhone only
    private func item(_ k: String) -> [CFString: Any] { [kSecClass: kSecClassGenericPassword, kSecAttrService: "ehs." + app, kSecAttrAccount: k] }
    func secret(_ k: String) -> String { lock.lock(); defer { lock.unlock() }; if let v = open[k] { return v }; var q = item(k); q[kSecReturnData] = true; q[kSecMatchLimit] = kSecMatchLimitOne; var r: CFTypeRef?; let s = SecItemCopyMatching(q as CFDictionary, &r); if s == errSecInteractionNotAllowed { return "" }; let v = (r as? Data).map { String(decoding: $0, as: UTF8.self) } ?? ""; open[k] = v; return v }
    func secret(_ k: String, _ v: String) { lock.lock(); defer { lock.unlock() }; if open[k] == v { return }; open[k] = v; SecItemDelete(item(k) as CFDictionary); if v.isEmpty { return }; var q = item(k); q[kSecValueData] = Data(v.utf8); q[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly; SecItemAdd(q as CFDictionary, nil) }

    func folder(_ n: String, cache: Bool = false) -> URL { var u = fm.urls(for: cache ? .cachesDirectory : .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent(n); try? fm.createDirectory(at: u, withIntermediateDirectories: true); var r = URLResourceValues(); r.isExcludedFromBackup = true; try? u.setResourceValues(r); return u }
    /// A fresh place for one file that another app is lent. What is older than a day goes.
    func fresh(_ name: String) -> URL { let g = folder("give", cache: true); for f in (try? fm.contentsOfDirectory(at: g, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [] { if let d = try? f.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate, d.timeIntervalSinceNow < -86400 { try? fm.removeItem(at: f) } }; let d = g.appendingPathComponent(UUID().uuidString); try? fm.createDirectory(at: d, withIntermediateDirectories: true); return d.appendingPathComponent(Hub.safe(name)) }
    static func safe(_ n: String) -> String { var s = n.components(separatedBy: CharacterSet(charactersIn: "/\\:*?\"<>|").union(.controlCharacters)).joined(separator: "_").trimmingCharacters(in: .whitespaces); while s.hasPrefix(".") { s.removeFirst() }; if s.count > 120 { let e = (s as NSString).pathExtension; s = String(s.prefix(105)) + (e.isEmpty || e.count > 10 ? "" : "." + e) }; return s.isEmpty ? "file" : s }
    static func free(_ d: URL, _ n: String) -> URL { var u = d.appendingPathComponent(n), k = 2; let e = (n as NSString).pathExtension, a = (n as NSString).deletingPathExtension; while FileManager.default.fileExists(atPath: u.path) { u = d.appendingPathComponent("\(a) (\(k))" + (e.isEmpty ? "" : "." + e)); k += 1 }; return u }

    /// The face, the finger, or the code of the iPhone. soft: an iPhone without any lock goes on without it.
    func bio(_ why: String, soft: Bool) throws { let c = LAContext(); var e: NSError?; if !c.canEvaluatePolicy(.deviceOwnerAuthentication, error: &e) { if soft { return }; throw Fault(text: "This iPhone has no code. Set one in Settings first.") }; let w = DispatchSemaphore(value: 0); var ok = false; c.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: why) { y, _ in ok = y; w.signal() }; w.wait(); if !ok { throw Fault(text: "It stays closed.") } }
    /// From the box into a file. It gets its name only when it is complete.
    func down(_ id: String, _ to: URL, step: ((Int64, Int64) -> Void)? = nil) throws {
        guard id.range(of: "^[0-9a-fA-F-]{32,36}$", options: .regularExpression) != nil else { throw Fault(text: "That is not there.") }; let part = to.appendingPathExtension("part"); fm.createFile(atPath: part.path, contents: nil); let f = try FileHandle(forWritingTo: part), w = DispatchSemaphore(value: 0); var st = 0, size: Int64 = -1, n: Int64 = 0, bad: Error?
        _ = try net.stream("/api/v1/files/files/\(id)/content", range: nil, head: { st = $0.statusCode; size = $0.expectedContentLength }, data: { d in do { try f.write(contentsOf: d); n += Int64(d.count); step?(n, size) } catch { bad = error } }, end: { e in bad = bad ?? e; w.signal() }); w.wait(); try? f.close(); if st != 200 || bad != nil || (size >= 0 && n != size) { try? fm.removeItem(at: part); throw Fault(text: st != 200 && st != 0 ? "The box does not give it." : "The line broke, or there is no room.") }; try? fm.removeItem(at: to); try fm.moveItem(at: part, to: to)
    }
}

/// iOS lets no app call out to everybody on the network without Apple's special leave. So every address of this Wi-Fi is asked, one by one.
enum Seek {
    private static var on = false
    static func go() { if on { return }; on = true; DispatchQueue.global().async { defer { on = false }; let q = OperationQueue(); q.maxConcurrentOperationCount = 40; let c = URLSessionConfiguration.ephemeral; c.timeoutIntervalForRequest = 3; c.timeoutIntervalForResource = 5; c.httpMaximumConnectionsPerHost = 1; let s = URLSession(configuration: c)
            for me in mine() { let p = me.split(separator: ".").map(String.init); if p.count != 4 { continue }; for k in 1..<255 where String(k) != p[3] { let at = "\(p[0]).\(p[1]).\(p[2]).\(k)"; q.addOperation { guard let u = URL(string: "http://\(at)/api/v1/desktop/hello") else { return }; let w = DispatchSemaphore(value: 0); s.dataTask(with: u) { d, r, _ in if let d = d, (r as? HTTPURLResponse)?.statusCode == 200 { let j = parse(d); if j["app"] as? String == "easyhotspot" && j["new"] as? Bool != true { let a = j["aid"] as? String ?? ""; Hub.one.net.moved(a, at, j["fp"] as? String ?? ""); Hub.one.tell("found", ["name": j["name"] as? String ?? at, "aid": a, "from": at]) } }; w.signal() }.resume(); w.wait() } } }; q.waitUntilAllOperationsAreFinished(); s.invalidateAndCancel() } }
    /// This iPhone's own addresses on Wi-Fi.
    static func mine() -> [String] { var r: [String] = [], p: UnsafeMutablePointer<ifaddrs>?; guard getifaddrs(&p) == 0 else { return r }; defer { freeifaddrs(p) }; var i = p; while let a = i { if let s = a.pointee.ifa_addr, s.pointee.sa_family == UInt8(AF_INET), String(cString: a.pointee.ifa_name).hasPrefix("en") { var h = [CChar](repeating: 0, count: 65); if getnameinfo(s, socklen_t(s.pointee.sa_len), &h, 65, nil, 0, NI_NUMERICHOST) == 0 { let t = String(cString: h); if !t.hasPrefix("169.254.") { r.append(t) } } }; i = a.pointee.ifa_next }; return r }
}
