import AVFoundation
import Foundation
import UIKit

/// What the screens may ask of the iPhone. The same questions as Bridge.java.
enum Bridge {
    static func go(_ op: String, _ d: Dict, _ m: Main) throws -> Dict {
        let h = Hub.one, n = h.net!; func s(_ k: String) -> String { d[k] as? String ?? "" }
        switch op {
        case "state": var o: Dict = ["in": n.isIn, "line": n.line == "off" && n.isIn ? "near" : n.line, "username": n.keep("username"), "files": true, "ios": true]; if n.known { o["box"] = ["name": n.keep("name"), "away": n.near.isEmpty] as Dict }; if h.app == "protect" { o["dns"] = Protect.dns }; return o
        case "http": let p = s("path"); guard p.hasPrefix("/api/v1/") || p.hasPrefix("/files/flows/api/") || p.hasPrefix("/f/sign/") else { throw Fault(text: "No.") }; let k = s("method"), r = d["raw"] != nil ? try n.raw(k, p, Data(base64Encoded: s("raw")), "application/octet-stream", wait: 120) : try n.call(k, p, d["body"] as? Dict ?? (k == "GET" ? nil : [:])); return ["status": r.status, "body": r.json]
        case "seek": Seek.go(); return [:]
        case "open": return try n.meet(s("host"), fresh: d["fresh"] as? Bool ?? false)
        case "knock": return ["number": try n.knock("\(s("name")), iPhone")]
        case "knocked": try n.knocked(); return [:]
        case "login": let was = h.plain.string(forKey: "who") ?? ""; try n.login(s("username"), s("password")); let now = n.keep("aid") + "|" + n.keep("username"); if now != was { if h.app == "photos" { Gallery.one.forget() }; main { m.forget() }; h.plain.set(now, forKey: "who") }; if h.app == "files" || h.app == "chat" { Later.askSigns() }; return [:]
        case "leave": if h.app == "photos" { Sync.one.stop() }; if h.app == "chat" { Ears.one.stop(); h.plain.removeObject(forKey: "since") }; n.leave(); n.forget(); h.secret("pin", ""); h.plain.set("", forKey: "who"); h.plain.removeObject(forKey: "rules"); main { m.forget() }; return [:]
        case "home": return [:]
        case "page": let p = s("path"); main { m.show(Page(p)) }; return [:]
        case "secret": let k = "js." + s("k"); if let v = d["v"] as? String { h.secret(k, v) }; return ["v": h.secret(k)]
        case "bio": try h.bio(s("why"), soft: d["soft"] as? Bool ?? false); m.opened = Date(); return ["pin": h.secret("pin")]
        case "biokeep": h.secret("pin", s("pin")); return [:]
        case "sharetext": m.share([s("text")]); return [:]
        case "sharedata": let u = h.fresh(s("name")); guard let x = Data(base64Encoded: s("data")) else { throw Fault(text: "There is nothing to share.") }; try x.write(to: u); m.share([u]); return [:]
        case "share": var l: [URL] = []; for x in (d["items"] as? [Dict] ?? []).prefix(50) { let u = h.fresh(x["n"] as? String ?? "file"); if h.app == "photos", let p = x["p"] as? String, !p.isEmpty { guard let f = try? Gallery.one.original(p) else { continue }; try FileManager.default.moveItem(at: f, to: u) } else if let p = x["path"] as? String, !p.isEmpty { try FileManager.default.copyItem(at: Disk.one.inside(p), to: u) } else { try h.down(x["id"] as? String ?? "", u) }; l.append(u) }; if l.isEmpty { throw Fault(text: "There is nothing to share.") }; m.share(l); return [:]
        default: return h.app == "photos" ? try photos(op, d, m) : h.app == "protect" ? try Protect.go(op, d, m) : h.app == "chat" ? try Ears.go(op, d, m) : h.app == "meet" ? try meet(op, d) : try files(op, d, m)
        }
    }
    /// Meeting Notes listens: also while the screen is dark, as iOS allows it with the sign of the microphone at the top.
    private static func meet(_ op: String, _ d: Dict) throws -> Dict {
        switch op {
        case "allow": let w = DispatchSemaphore(value: 0); var ok = false; AVAudioSession.sharedInstance().requestRecordPermission { ok = $0; w.signal() }; w.wait(); if !ok { throw Fault(text: "Without the microphone it cannot listen. Allow it in Settings, Meeting Notes.") }; return [:]
        case "hear": let on = d["on"] as? Bool ?? false, a = AVAudioSession.sharedInstance(); if on { try? a.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetooth, .mixWithOthers]); try? a.setActive(true) } else { try? a.setActive(false, options: .notifyOthersOnDeactivation) }; main { UIApplication.shared.isIdleTimerDisabled = on }; return [:]
        default: throw Fault(text: "What?")
        }
    }
    private static func photos(_ op: String, _ d: Dict, _ m: Main) throws -> Dict {
        let g = Gallery.one, y = Sync.one, ids = d["ids"] as? [String] ?? []
        switch op {
        case "photos": if !g.may { g.ask() }; g.scan(); return ["rows": g.rows()]
        case "settings": return ["set": y.rules, "sync": y.state]
        case "set": if d["on"] as? Bool == true && !g.may { g.ask(); if !g.may { throw Fault(text: "Without your photos there is nothing to send. Allow them in Settings, EHS Photos.") } }; let r = y.set(d); if r["on"] as? Bool == true { y.start(hand: true) } else { y.stop() }; Hub.one.tell("gallery", [:]); return r
        case "sync": y.start(hand: true); return [:]
        case "stop": y.stop(); return [:]
        case "dirs": return ["dirs": g.dirs(y.off)]
        case "shas": var o: Dict = [:]; for i in ids { if let f = try? g.original(i), let x = try? sha256(file: f) { o[i] = [x.0, x.1] as [Any]; try? FileManager.default.removeItem(at: f) } }; return o
        case "delete": try g.delete(ids); g.scan(); return [:]
        case "save": for x in d["items"] as? [[Any]] ?? [] where x.count > 2 { Carry.one.add(x[1] as? String ?? "photo") { j in let f = Hub.one.fresh(x[1] as? String ?? "photo.jpg"); try Hub.one.down(x[0] as? String ?? "", f) { j.at($0, $1) }; try g.take(f, Date(timeIntervalSince1970: Double(whole(x[2])) / 1000)); try? FileManager.default.removeItem(at: f) } }; return [:]
        default: throw Fault(text: "What?")
        }
    }
    static func files(_ op: String, _ d: Dict, _ m: Main) throws -> Dict {
        let k = Disk.one, h = Hub.one, ps = d["paths"] as? [String] ?? []; func s(_ x: String) -> String { d[x] as? String ?? "" }; func locked() throws { if m.opened.timeIntervalSinceNow < -300 { throw Fault(text: "Open the safe with your face or finger first.") } }
        switch op {
        case "badge": let n = Int(whole(d["n"])); main { UIApplication.shared.applicationIconBadgeNumber = n }; return [:]
        case "grant": return [:]
        case "incoming": return ["files": m.given.map { ["name": $0.lastPathComponent] }]
        case "incomingkeep": for f in m.given { try FileManager.default.copyItem(at: f, to: Hub.free(k.own, f.lastPathComponent)) }; m.given = []; return [:]
        case "camera": if let u = m.camera() { Serve.shot = u; return ["ok": true] }; return ["ok": false]
        case "addfolder": guard let u = m.folder() else { return [:] }; try k.add(u); return [:]
        case "dropfolder": k.drop(s("path")); return [:]
        case "openfile": if !s("path").isEmpty { let u = try k.inside(s("path")); m.look(u) } else { let u = h.fresh(s("name")); try h.down(s("id"), u); m.look(u) }; return [:]
        case "tobox": var l: [URL] = []; if d["incoming"] as? Bool == true { l = m.given; m.given = [] } else { l = try ps.map { try k.inside($0) } }; if l.isEmpty { throw Fault(text: "There is nothing to send.") }; let to = s("folder"), move = d["move"] as? Bool ?? false; if d["wait"] as? Bool == true { return ["ids": try l.map { try k.up($0, to, nil) ?? "" }] }; for f in l { Carry.one.add(f.lastPathComponent) { j in _ = try k.up(f, to, j); if move { try k.trash([f.path]) } } }; return [:]
        case "frombox": let to = s("dir").isEmpty ? k.own : try k.inside(s("dir")); for x in d["items"] as? [[Any]] ?? [] where x.count > 1 { let n = Hub.safe(x[1] as? String ?? "file"); Carry.one.add(n) { j in try h.down(x[0] as? String ?? "", Hub.free(to, n)) { j.at($0, $1) } } }; return [:]
        case "roots": return ["roots": k.roots()]
        case "list": return try k.list(s("path"))
        case "mkdir": try k.mkdir(s("path"), s("name")); return [:]
        case "rename": try k.rename(s("path"), s("name")); return [:]
        case "copy": try k.carry(ps, s("to"), move: false); return [:]
        case "move": try k.carry(ps, s("to"), move: true); return [:]
        case "trash": try k.trash(ps); return [:]
        case "binlist": return ["rows": k.bin()]
        case "binback": try k.back(s("id")); return [:]
        case "binempty": k.empty(); return [:]
        case "write": guard let x = Data(base64Encoded: s("data")) else { throw Fault(text: "It could not be saved.") }; try x.write(to: s("path").isEmpty ? Hub.free(k.own, Hub.safe(s("name"))) : k.inside(s("path")), options: .atomic); return [:]
        case "zip": try k.zip(ps, s("to")); return [:]
        case "unzip": throw Fault(text: "On an iPhone press the zip in the Files app. iOS opens it there.")
        case "findfiles": return ["rows": k.find(s("q"))]
        case "weigh": return k.weigh()
        case "vaultin": for p in ps { try k.vaultIn(k.inside(p)) }; return [:]
        case "vaultlist": try locked(); return ["rows": k.vaultList()]
        case "vaultsee": try locked(); m.look(try k.vaultOut(s("id"), nil)); return [:]
        case "vaultout": try locked(); _ = try k.vaultOut(s("id"), k.own); return [:]
        case "vaultdel": try locked(); k.vaultDel(s("id")); return [:]
        default: throw Fault(text: "What?")
        }
    }
}

/// Files between the iPhone and the box, one after the other. In the background iOS gives half a minute; what is left goes on when the app is open again.
final class Carry {
    static let one = Carry()
    private let q = DispatchQueue(label: "carry"); private var wait = 0
    final class Job { let id = Int.random(in: 1...0xfffffff), name: String; private var last = Date.distantPast; init(_ n: String) { name = n }; func say(_ st: String, _ done: Int64, _ total: Int64, _ t: String) { Hub.one.tell("job", ["id": id, "name": name, "total": total, "done": done, "state": st, "say": t]) }; func at(_ n: Int64, _ total: Int64) { if last.timeIntervalSinceNow > -0.35 { return }; last = Date(); say("run", n, max(0, total), "") } }
    func add(_ name: String, _ f: @escaping (Job) throws -> Void) { let j = Job(name); j.say("run", 0, 0, ""); let b = UIApplication.shared; var t = UIBackgroundTaskIdentifier.invalid; main { t = b.beginBackgroundTask { b.endBackgroundTask(t); t = .invalid } }; q.async { defer { main { if t != .invalid { b.endBackgroundTask(t); t = .invalid } } }; for i in 0... { do { try f(j); return j.say("done", 1, 1, "") } catch { if (error as? Fault)?.off == true && i < 20 { Thread.sleep(forTimeInterval: 6); continue }; return j.say("bad", 0, 0, "\(name): \(error.localizedDescription)") } } } }
}
