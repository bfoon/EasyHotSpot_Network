import BackgroundTasks
import Foundation
import UIKit
import UserNotifications

@main final class App: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    func application(_ a: UIApplication, didFinishLaunchingWithOptions o: [UIApplication.LaunchOptionsKey: Any]?) -> Bool { if Hub.one.app == "chat" { UNUserNotificationCenter.current().delegate = Ears.one }; if Hub.one.app != "protect" { Later.register() }; let w = UIWindow(frame: UIScreen.main.bounds); w.rootViewController = Main(); w.makeKeyAndVisible(); window = w; if let u = o?[.url] as? URL { open(u) }; return true }
    func application(_ a: UIApplication, open u: URL, options: [UIApplication.OpenURLOptionsKey: Any] = [:]) -> Bool { open(u); return true }
    private func open(_ u: URL) { (window?.rootViewController as? Main)?.take(u) }
    func applicationDidBecomeActive(_ a: UIApplication) { if Hub.one.app == "chat" { Ears.one.start() }; Hub.one.net.again(); Disk.wipe(); if Hub.one.app == "photos" && Hub.one.net.isIn { Sync.one.start(hand: false) } }
    func applicationDidEnterBackground(_ a: UIApplication) { if Hub.one.app == "chat" && !Ears.one.call { Ears.one.stop() }; Later.plan() }
}

/// What iOS lets an app do while nobody looks. iOS itself decides when: often at night, on the charger.
enum Later {
    private static let soon = "gm.easysolutions.ehs.soon", long = "gm.easysolutions.ehs.long"
    static func register() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: soon, using: nil) { t in plan(); t.expirationHandler = { Sync.one.stop() }; if Hub.one.app == "photos" { Sync.one.start(hand: false) { t.setTaskCompleted(success: $0) } } else { DispatchQueue.global().async { t.setTaskCompleted(success: Hub.one.app == "chat" ? Ears.news() : Hub.one.app == "meet" ? true : desk()) } } }
        if Hub.one.app == "photos" { BGTaskScheduler.shared.register(forTaskWithIdentifier: long, using: nil) { t in plan(); t.expirationHandler = { Sync.one.stop() }; Sync.one.start(hand: false) { t.setTaskCompleted(success: $0) } } }
    }
    static func plan() { guard Hub.one.net.isIn, Hub.one.app != "protect" else { return }; let a = BGAppRefreshTaskRequest(identifier: soon); a.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60); try? BGTaskScheduler.shared.submit(a); if Hub.one.app == "photos" { let b = BGProcessingTaskRequest(identifier: long); b.requiresNetworkConnectivity = true; b.requiresExternalPower = Sync.one.rules["charge"] as? Bool ?? false; b.earliestBeginDate = Date(timeIntervalSinceNow: 30 * 60); try? BGTaskScheduler.shared.submit(b) } }
    static func askSigns() { UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound]) { _, _ in } }
    /// EHS Files: what waits for a name.
    private static func desk() -> Bool {
        guard Hub.one.net.isIn, let d = try? Net.ok(Hub.one.net.call("GET", "/api/v1/pocket/desk")).json else { return false }; let had = Set(Hub.one.plain.stringArray(forKey: "told") ?? []); var now: Set<String> = []; func say(_ k: String, _ t: String, _ b: String) { now.insert(k); if had.contains(k) { return }; let c = UNMutableNotificationContent(); c.title = t; c.body = b; c.sound = .default; UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: k, content: c, trigger: nil)) }
        for x in d["sign"] as? [Dict] ?? [] { say(x["token"] as? String ?? "", "\(x["from"] as? String ?? "Somebody") asks for your signature", x["title"] as? String ?? "") }; for x in d["todo"] as? [Dict] ?? [] { let r = x["row"] as? Dict ?? [:], f = (x["facts"] as? [[String]])?.first; say(x["id"] as? String ?? "", "\(r["who"] as? String ?? "Somebody") asks for your \(x["kind"] as? String == "sign" ? "signature" : "decision")", f?.last ?? r["title"] as? String ?? "") }
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: Array(had.subtracting(now))); Hub.one.plain.set(Array(now), forKey: "told"); let n = now.count; main { UIApplication.shared.applicationIconBadgeNumber = n }; return true
    }
}
