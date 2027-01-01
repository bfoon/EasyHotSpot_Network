import AVFoundation
import CoreLocation
import Foundation
import UIKit
import UserNotifications

/// EHS Chat's open line to the box (apps/chat/server.py), while the app is open. iOS keeps no line for a closed app: then iOS itself decides when the app may ask
/// what is new (Later), and a call rings only while the app is open.
final class Ears: NSObject, UNUserNotificationCenterDelegate {
    static let one = Ears()
    private let q = DispatchQueue(label: "ears"), lock = NSLock()
    private var on = false, turn = 0, halt: (() -> Void)?
    private(set) var call = false

    func start() { lock.lock(); let was = on; on = true; if !was { turn += 1 }; let n = turn; lock.unlock(); if !was && Hub.one.net.isIn { q.async { self.run(n) } } else if !was { lock.lock(); on = false; lock.unlock() } }
    func stop() { lock.lock(); on = false; turn += 1; let h = halt; halt = nil; lock.unlock(); h?() }
    func again() { lock.lock(); let h = halt; halt = nil; lock.unlock(); h?() }
    private func mine(_ n: Int) -> Bool { lock.lock(); defer { lock.unlock() }; return on && turn == n }

    private func run(_ n: Int) {
        while mine(n) && Hub.one.net.isIn {
            let w = DispatchSemaphore(value: 0); var buf = Data(), ok = false
            do {
                let t = try Net.ok(Hub.one.net.call("GET", "/api/v1/pocket/chat/ticket")).json["ticket"] as? String ?? ""
                let h = try Hub.one.net.stream("/api/v1/pocket/line/ears?t=\(t.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? "")&bg=0", range: nil, head: { r in ok = r.statusCode == 200; if ok { Hub.one.tell("up", ["on": true]) } }, data: { d in
                    if !ok { return }; buf.append(d); let end = Data("\n\n".utf8)
                    while let r = buf.range(of: end) { let l = buf.subdata(in: buf.startIndex..<r.lowerBound); buf.removeSubrange(buf.startIndex..<r.upperBound); if l.starts(with: Data("data: ".utf8)) { let e = parse(l.dropFirst(6)); if !e.isEmpty { Hub.one.tell("ev", e) } } }
                }, end: { _ in w.signal() })
                lock.lock(); let still = on && turn == n; if still { halt = h }; lock.unlock(); if !still { h() }; w.wait()
            } catch { if let f = error as? Fault, f.status == 401 || f.status == 403 { break } }
            Hub.one.tell("up", ["on": false]); if mine(n) { Thread.sleep(forTimeInterval: 1.5) }
        }
        lock.lock(); if turn == n { on = false }; lock.unlock()
    }

    // MARK: what the screens ask
    static func go(_ op: String, _ d: Dict, _ m: Main) throws -> Dict {
        let h = Hub.one; func s(_ k: String) -> String { d[k] as? String ?? "" }
        switch op {
        case "ears": Later.askSigns(); one.start(); return [:]
        case "alert": if d["hide"] != nil { h.plain.set(d["hide"] as? Bool ?? false, forKey: "hide") }; if d["how"] != nil || d["awake"] != nil { main { if let u = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(u) } } }; return ["how": "slow", "hide": h.plain.bool(forKey: "hide"), "ios": true]
        case "locks": h.plain.set(d["ids"] as? [String] ?? [], forKey: "locks"); return [:]
        case "badge": let n = Int(whole(d["n"])); main { UIApplication.shared.applicationIconBadgeNumber = n }; if n == 0 { UNUserNotificationCenter.current().removeAllDeliveredNotifications() }; return [:]
        case "allow": return [:]
        case "incall": let v = d["on"] as? Bool ?? false; one.call = v; let a = AVAudioSession.sharedInstance(); if v { try? a.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetooth]); try? a.setActive(true) } else { try? a.setCategory(.playback); try? a.setActive(false, options: .notifyOthersOnDeactivation) }; main { UIApplication.shared.isIdleTimerDisabled = v }; return [:]
        case "noshot": return [:]
        case "web": guard let u = URL(string: s("url")), ["http", "https"].contains(u.scheme ?? "") else { throw Fault(text: "That is not an address.") }; main { UIApplication.shared.open(u) }; return [:]
        case "given": return onMain { let r: Dict = ["text": m.text, "go": m.go]; m.text = ""; m.go = ""; return r }
        case "where": return try Spot.find()
        case "camera", "openfile", "incoming", "tobox": return try Bridge.files(op, d, m)
        default: throw Fault(text: "What?")
        }
    }

    // MARK: signs of iOS
    static func news() -> Bool {
        let h = Hub.one; guard h.net.isIn else { return false }; let since = h.plain.string(forKey: "since") ?? "", hide = h.plain.bool(forKey: "hide"), locks = h.plain.stringArray(forKey: "locks") ?? []
        guard let d = try? Net.ok(h.net.call("GET", "/api/v1/pocket/chat/news" + (since.isEmpty ? "" : "?since=" + (since.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? "")))).json else { return false }; h.plain.set(d["now"] as? String ?? "", forKey: "since")
        for x in d["rows"] as? [Dict] ?? [] { let c = UNMutableNotificationContent(), chat = x["c"] as? String ?? ""; c.title = hide ? "EHS Chat" : x["title"] as? String ?? ""; c.body = hide || locks.contains(chat) ? "New message" : x["text"] as? String ?? ""; c.threadIdentifier = chat; c.userInfo = ["c": chat]; if x["hush"] as? Bool != true { c.sound = .default }; UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: x["id"] as? String ?? UUID().uuidString, content: c, trigger: nil)) }
        let n = Int(whole(d["un"])); main { UIApplication.shared.applicationIconBadgeNumber = n }; return true
    }
    func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse, withCompletionHandler done: @escaping () -> Void) { let chat = r.notification.request.content.userInfo["c"] as? String ?? ""; main { if let p = Hub.one.page, !chat.isEmpty { p.go = "c:" + chat; p.told("go", [:]) }; done() } }
}

/// Where the iPhone is, once, when somebody pressed "I am here".
final class Spot: NSObject, CLLocationManagerDelegate {
    private let m = CLLocationManager(), w = DispatchSemaphore(value: 0)
    private var best: CLLocation?, no = false
    static func find() throws -> Dict { let s: Spot = onMain { let s = Spot(); s.m.delegate = s; s.m.desiredAccuracy = kCLLocationAccuracyBest; if s.m.authorizationStatus == .notDetermined { s.m.requestWhenInUseAuthorization() } else { s.m.startUpdatingLocation() }; return s }; _ = s.w.wait(timeout: .now() + 25); onMain { s.m.stopUpdatingLocation() }; if s.no { throw Fault(text: "Allow the place first, in Settings, EHS Chat.") }; guard let b = s.best else { throw Fault(text: "The iPhone does not know where it is. Try it near a window or outside.") }; return ["la": b.coordinate.latitude, "lo": b.coordinate.longitude, "near": b.horizontalAccuracy.rounded()] }
    func locationManagerDidChangeAuthorization(_ m: CLLocationManager) { switch m.authorizationStatus { case .denied, .restricted: no = true; w.signal(); case .authorizedWhenInUse, .authorizedAlways: m.startUpdatingLocation(); default: break } }
    func locationManager(_ m: CLLocationManager, didUpdateLocations l: [CLLocation]) { for x in l where x.horizontalAccuracy > 0 && (best == nil || x.horizontalAccuracy < best!.horizontalAccuracy) { best = x }; if let b = best, b.horizontalAccuracy < 50 { w.signal() } }
    func locationManager(_ m: CLLocationManager, didFailWithError e: Error) { }
}
