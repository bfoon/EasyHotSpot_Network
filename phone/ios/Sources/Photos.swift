import Foundation
import Photos
import UIKit

/// The photos of this iPhone, and what became of each one. A small file beside the library remembers it.
final class Gallery: NSObject, PHPhotoLibraryChangeObserver {
    static let one = Gallery()
    struct Mark: Codable { var name = "", dir = "", size: Int64 = 0, sha = "", box = "", st = "", small = false, tries = 0, t: Double = 0 }
    private let lock = NSRecursiveLock(), img = PHCachingImageManager()
    private var all: [PHAsset] = [], marks: [String: Mark] = [:], films: [String: URL] = [:], saved = Date.distantPast, watching = false
    private var store: URL { Hub.one.folder("gallery").appendingPathComponent("marks.json") }
    override private init() { super.init(); if let d = try? Data(contentsOf: store), let m = try? JSONDecoder().decode([String: Mark].self, from: d) { marks = m } }

    var may: Bool { let s = PHPhotoLibrary.authorizationStatus(for: .readWrite); return s == .authorized || s == .limited }
    func ask() { let w = DispatchSemaphore(value: 0); PHPhotoLibrary.requestAuthorization(for: .readWrite) { _ in w.signal() }; w.wait() }
    static func ref(_ a: PHAsset) -> String { String(a.localIdentifier.prefix(36)) }
    func asset(_ ref: String) -> PHAsset? { guard ref.count == 36 else { return nil }; return PHAsset.fetchAssets(withLocalIdentifiers: [ref + "/L0/001"], options: nil).firstObject }
    func photoLibraryDidChange(_ c: PHChange) { DispatchQueue.global().asyncAfter(deadline: .now() + 3) { Hub.one.tell("gallery", [:]); Sync.one.start(hand: false) } }

    func scan() {
        guard may else { return }; if !watching { watching = true; PHPhotoLibrary.shared().register(self) }; let o = PHFetchOptions(); o.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]; o.includeAssetSourceTypes = [.typeUserLibrary, .typeiTunesSynced]; let r = PHAsset.fetchAssets(with: o); var l: [PHAsset] = []; l.reserveCapacity(r.count); r.enumerateObjects { a, _, _ in if a.mediaType == .image || a.mediaType == .video { l.append(a) } }
        var where0: [String: String] = [:]; PHAssetCollection.fetchAssetCollections(with: .album, subtype: .albumRegular, options: nil).enumerateObjects { c, _, _ in let n = c.localizedTitle ?? ""; if n.isEmpty || n.hasPrefix("EHS") { return }; PHAsset.fetchAssets(in: c, options: nil).enumerateObjects { a, _, _ in where0[Gallery.ref(a)] = n } }
        var new: [String: Mark] = [:]; for a in l { let k = Gallery.ref(a), t = a.modificationDate?.timeIntervalSince1970 ?? 0; lock.lock(); var m = marks[k]; lock.unlock(); if m == nil || m!.size == 0 || abs(m!.t - t) > 1 && m!.st != "ok" { var x = m ?? Mark(); if let f = Gallery.main(a) { x.name = f.originalFilename; x.size = (f.value(forKey: "fileSize") as? NSNumber)?.int64Value ?? 1 }; x.t = t; m = x }; m!.dir = a.mediaSubtypes.contains(.photoScreenshot) ? "Screenshots" : where0[k] ?? "Camera"; new[k] = m! }
        lock.lock(); all = l; marks = new; lock.unlock(); save(true)
    }
    /// What the person sees: the edited picture if there is one, and the picture of a Live Photo.
    static func main(_ a: PHAsset) -> PHAssetResource? { let r = PHAssetResource.assetResources(for: a), w: [PHAssetResourceType] = a.mediaType == .video ? [.fullSizeVideo, .video] : [.fullSizePhoto, .photo]; for t in w { if let x = r.first(where: { $0.type == t }) { return x } }; return r.first }
    private func save(_ now: Bool = false) { lock.lock(); defer { lock.unlock() }; if !now && saved.timeIntervalSinceNow > -5 { return }; saved = Date(); if let d = try? JSONEncoder().encode(marks) { try? d.write(to: store, options: .atomic) } }
    func mark(_ k: String) -> Mark { lock.lock(); defer { lock.unlock() }; return marks[k] ?? Mark() }
    func set(_ k: String, _ m: Mark, now: Bool = false) { lock.lock(); marks[k] = m; lock.unlock(); save(now) }
    func flush() { save(true) }
    func forget() { lock.lock(); for k in marks.keys { marks[k]!.box = ""; marks[k]!.st = ""; marks[k]!.small = false; marks[k]!.tries = 0 }; lock.unlock(); save(true) }
    func rows() -> [[Any]] { lock.lock(); defer { lock.unlock() }; return all.map { a in let k = Gallery.ref(a), m = marks[k] ?? Mark(); return [k, Int64((a.creationDate ?? Date()).timeIntervalSince1970 * 1000), a.pixelWidth, a.pixelHeight, a.mediaType == .video ? 1 : 0, a.duration, m.size, m.name, m.dir, m.box, m.st] } }
    func dirs(_ off: Set<String>) -> [Dict] { lock.lock(); defer { lock.unlock() }; var d: [String: (Int, Int64)] = [:]; for m in marks.values { let x = d[m.dir] ?? (0, 0); d[m.dir] = (x.0 + 1, x.1 + m.size) }; return d.sorted { $0.value.0 > $1.value.0 }.map { ["name": $0.key, "n": $0.value.0, "size": $0.value.1, "off": off.contains($0.key)] } }
    /// What still has to go, the newest first.
    func waiting(dear: Bool, small: Bool, video: Bool, off: Set<String>) -> [(PHAsset, Mark)] { lock.lock(); defer { lock.unlock() }; return all.compactMap { a in guard let m = marks[Gallery.ref(a)], m.st != "bad", !off.contains(m.dir), m.box.isEmpty || (m.small && !(dear && small)), a.mediaType == .image || (video && !(dear && small)) else { return nil }; return (a, m) } }
    var halves: Bool { lock.lock(); defer { lock.unlock() }; return marks.values.contains { $0.small } }

    func picture(_ ref: String, _ px: CGFloat) -> Data? { guard let a = asset(ref) else { return nil }; let o = PHImageRequestOptions(); o.isSynchronous = true; o.isNetworkAccessAllowed = true; o.deliveryMode = .highQualityFormat; o.resizeMode = px < 500 ? .fast : .exact; var r: Data?; img.requestImage(for: a, targetSize: CGSize(width: px, height: px), contentMode: px < 500 ? .aspectFill : .aspectFit, options: o) { i, _ in r = i?.jpegData(compressionQuality: px < 500 ? 0.82 : 0.9) }; return r }
    /// The original as a file of our own. Who asks for it deletes it. From iCloud it comes first.
    func original(_ ref: String) throws -> URL { guard let a = asset(ref), let r = Gallery.main(a) else { throw Fault(text: "The photo is gone.") }; let u = Hub.one.folder("way", cache: true).appendingPathComponent(UUID().uuidString), o = PHAssetResourceRequestOptions(); o.isNetworkAccessAllowed = true; let w = DispatchSemaphore(value: 0); var bad: Error?; PHAssetResourceManager.default().writeData(for: r, toFile: u, options: o) { bad = $0; w.signal() }; w.wait(); if let e = bad { try? FileManager.default.removeItem(at: u); throw e }; return u }
    func film(_ ref: String) -> URL? { lock.lock(); let had = films[ref]; lock.unlock(); if let u = had, FileManager.default.fileExists(atPath: u.path) { return u }; guard let a = asset(ref), a.mediaType == .video, let u = try? original(ref) else { return nil }; lock.lock(); for x in films.values { try? FileManager.default.removeItem(at: x) }; films = [ref: u]; lock.unlock(); return u }
    func delete(_ ids: [String]) throws { let a = ids.compactMap { asset($0) }; if a.isEmpty { return }; do { try PHPhotoLibrary.shared().performChangesAndWait { PHAssetChangeRequest.deleteAssets(a as NSArray) } } catch { throw Fault(text: "They stay on the iPhone.") } }
    func take(_ f: URL, _ t: Date) throws { let v = Serve.mime(f.lastPathComponent).hasPrefix("video/"); try PHPhotoLibrary.shared().performChangesAndWait { let r = PHAssetCreationRequest.forAsset(); r.creationDate = t; r.addResource(with: v ? .video : .photo, fileURL: f, options: nil) } }
}

/// Photos go to the box: the newest first, each once, by the rules its owner set. The same rules as Sync.java.
final class Sync {
    static let one = Sync()
    private let h = Hub.one, g = Gallery.one, q = DispatchQueue(label: "sync", qos: .utility), lock = NSLock()
    private var run = false, halt = false, left = 0, total = 0, say = ""
    var rules: Dict { var s = parse(h.plain.data(forKey: "rules") ?? Data()); for (k, v) in ["first": true, "video": true, "mb": 100] as Dict where s[k] == nil { s[k] = v }; return s }
    var off: Set<String> { Set(rules["off"] as? [String] ?? []) }
    private func yes(_ k: String) -> Bool { rules[k] as? Bool ?? false }
    func set(_ d: Dict) -> Dict { var s = rules; for (k, v) in d { s[k] = v }; if let o = d["off"] as? [String] { s["dirsay"] = o.isEmpty ? "All of them" : "\(o.count) \(o.count == 1 ? "stays" : "stay") on the phone" }; h.plain.set(bytes(s), forKey: "rules"); Later.plan(); return s }
    var state: Dict { ["state": run ? "run" : "idle", "left": left, "total": max(total, left), "say": say, "at": h.plain.object(forKey: "at") ?? NSNull()] }
    func stop() { halt = true }
    private func day() -> String { let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyyMMdd"; return f.string(from: Date()) }
    private var used: Int64 { get { h.plain.string(forKey: "day") == day() ? Int64(h.plain.integer(forKey: "used")) : 0 } set { h.plain.set(day(), forKey: "day"); h.plain.set(Int(newValue), forKey: "used") } }
    private func tell() { h.tell("sync", state) }

    func start(hand: Bool, done: ((Bool) -> Void)? = nil) { let app = UIApplication.shared; var t = UIBackgroundTaskIdentifier.invalid; main { t = app.beginBackgroundTask { self.halt = true; app.endBackgroundTask(t); t = .invalid } }; q.async { let ok = self.go(hand); self.g.flush(); done?(ok); main { if t != .invalid { app.endBackgroundTask(t); t = .invalid } } } }
    private struct Halt: Error { var say: String }
    private func ask(_ hand: Bool) throws { if halt { throw Halt(say: "Paused.") }; if !yes("on") { throw Halt(say: "") }; if !hand && yes("charge") && onMain({ UIDevice.current.isBatteryMonitoringEnabled = true; return UIDevice.current.batteryState == .unplugged }) { throw Halt(say: "Waits for the charger.") } }
    private func go(_ hand: Bool) -> Bool {
        lock.lock(); if run { lock.unlock(); return true }; run = true; halt = false; lock.unlock(); var end = "", clean = true; let count = { self.g.waiting(dear: false, small: false, video: self.yes("video"), off: self.off).count }; defer { run = false; say = end; left = count(); total = max(total, left); tell() }
        do { guard h.net.isIn, yes("on") else { return true }; g.scan(); try ask(hand); let dear = h.dear, small = dear && !yes("mobile"); if small && !yes("first") { throw Halt(say: "Waits for Wi-Fi.") }; let l = g.waiting(dear: dear, small: small, video: yes("video"), off: off); left = l.count; total = l.count; say = ""; tell(); if l.isEmpty { if small && g.halves { end = "The originals follow on Wi-Fi." }; return true }; _ = try h.net.base(); h.net.key("iPhone"); var dev = h.plain.string(forKey: "device") ?? ""; if dev.isEmpty { dev = UUID().uuidString; h.plain.set(dev, forKey: "device") }
            guard let set = (try Net.ok(h.net.call("POST", "/api/v1/pocket/phone", ["name": onMain { UIDevice.current.name }, "device": dev])).json["backup"] as? Dict)?["id"] as? String else { throw Fault(text: "The box answered oddly.") }; var sent = 0
            for (a, was) in l { try ask(hand); if h.dear != dear { return false }; let k = Gallery.ref(a); var m = was, f: URL?; defer { if let f = f { try? FileManager.default.removeItem(at: f) } }; let key = "\(m.dir)/\(m.name)|\(Int64((a.creationDate ?? Date()).timeIntervalSince1970))"
                do { let big = dear && !small && whole(rules["mb"]) > 0 && used + m.size > whole(rules["mb"]) * 1_000_000; if small || big { if big && !(yes("first") && m.box.isEmpty && a.mediaType == .image) { left -= 1; clean = false; continue }; guard m.box.isEmpty, let d = g.picture(k, 1600), let j = UIImage(data: d)?.jpegData(compressionQuality: 0.78) else { left -= 1; continue }; let u = h.fresh("small.jpg"); try j.write(to: u); let n = (m.name as NSString).deletingPathExtension + ".jpg"; let r = try h.net.put(u, about(a, m, set, key, n)); try? FileManager.default.removeItem(at: u); let id = r["id"] as? String ?? ""; try Net.ok(h.net.call("POST", "/api/v1/pocket/small", ["file": id])); used += Int64(j.count); m.box = id; m.small = true; m.st = "small" }
                    else { let o = try g.original(k); f = o; let x = try sha256(file: o); m.sha = x.0; m.size = x.1; let have = try Net.ok(h.net.call("POST", "/api/v1/pocket/known", ["backup": set, "items": [["key": key, "sha": x.0, "size": x.1, "mtime": Int64((a.creationDate ?? Date()).timeIntervalSince1970)] as Dict]])).json["have"] as? Dict; if let id = have?[key] as? String, !id.isEmpty { m.box = id } else { var i = about(a, m, set, key, m.name); i["sha256"] = x.0; let r = try h.net.put(o, i) { _ in if self.halt { throw Halt(say: "Paused.") } }; m.box = r["id"] as? String ?? ""; if dear { used += x.1 } }; m.small = false; m.st = "ok"; m.tries = 0 }; g.set(k, m); sent += 1 }
                catch let e as Halt { throw e } catch let e as Fault where e.off || [401, 403, 423].contains(e.status) { throw e } catch is URLError { throw Fault.gone } catch { m.tries += 1; if m.tries >= 5 { m.st = "bad" }; g.set(k, m); clean = false }
                left -= 1; if sent % 3 == 0 || left < 5 { tell() } }
            _ = try? h.net.call("POST", "/api/v1/files/backups/\(set)", ["action": "report", "sent": sent]); h.plain.set(Int64(Date().timeIntervalSince1970 * 1000), forKey: "at"); if g.halves { end = "The originals follow on Wi-Fi." }; return clean }
        catch let e as Halt { end = e.say; return true } catch let e as Fault { end = e.off ? "Your box does not answer now. It goes on by itself." : e.text; return e.status == 401 } catch { end = "The line broke. It goes on by itself."; return false }
    }
    private func about(_ a: PHAsset, _ m: Gallery.Mark, _ set: String, _ key: String, _ name: String) -> Dict { let d = a.creationDate ?? Date(), f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy/yyyy-MM"; return ["backup": set, "key": key, "name": name, "mtime": Int64(d.timeIntervalSince1970), "rel": f.string(from: d) + " " + m.dir.replacingOccurrences(of: "/", with: " ")] }
}
