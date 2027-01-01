import Foundation
import LocalAuthentication
import NetworkExtension
import UIKit

/// EasyProtect on an iPhone. iOS lets no app look at the others, and needs no such app. What it can do: seal the names the iPhone asks for, smell at the network, and look behind a link.
enum Protect {
    static var dns = true
    private static func wait(_ f: (@escaping (Error?) -> Void) -> Void) throws { let w = DispatchSemaphore(value: 0); var e: Error?; f { e = $0; w.signal() }; w.wait(); if let e = e { throw e } }
    private static func state(need: Bool = false) -> Dict { let m = NEDNSSettingsManager.shared(); var on = false; do { try wait { m.loadFromPreferences(completionHandler: $0) }; on = m.isEnabled } catch { dns = false }; return ["on": on, "shut": false, "via": on ? "quad9" : "", "need": need && !on, "set": [:] as Dict, "let": [Any](), "mine": [Any]()] }
    static func go(_ op: String, _ d: Dict, _ m: Main) throws -> Dict {
        switch op {
        case "guardstate": return state()
        case "guard": let g = NEDNSSettingsManager.shared(); do { try wait { g.loadFromPreferences(completionHandler: $0) }; if d["on"] as? Bool == true { let s = NEDNSOverHTTPSSettings(servers: ["9.9.9.9", "149.112.112.112", "2620:fe::fe", "2620:fe::9"]); s.serverURL = URL(string: "https://dns.quad9.net/dns-query"); g.dnsSettings = s; g.localizedDescription = "EasyProtect"; try wait { g.saveToPreferences(completionHandler: $0) } } else { try wait { g.removeFromPreferences(completionHandler: $0) } } } catch { dns = false; throw Fault(text: "This copy of the app may not do that. Use the profile below: it does the same.") }; return state(need: true)
        case "log": return ["rows": [Any]()]
        case "given": let t = onMain { () -> String in let t = m.text; m.text = ""; return t }; return ["text": t]
        case "paste": return ["text": onMain { UIPasteboard.general.string ?? "" }]
        case "profile": let b = Hub.one.net.near.isEmpty ? Hub.one.net.away : Hub.one.net.near; guard let u = URL(string: b + "/pocket/protect.mobileconfig"), !b.isEmpty else { return ["none": true] }; main { UIApplication.shared.open(u) }; return [:]
        case "fix": main { if let u = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(u) } }; return [:]
        case "netcheck": return net()
        case "phonecheck": return phone()
        case "peek": return peek(d["url"] as? String ?? "")
        default: throw Fault(text: "That works on Android.")
        }
    }
    private final class Ask: NSObject, URLSessionDataDelegate { var head: HTTPURLResponse?, body = Data(), bad: Error?, issuer = "", days = -1, most = 300_000; let done = DispatchSemaphore(value: 0)
        func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
        func urlSession(_ s: URLSession, dataTask: URLSessionDataTask, didReceive r: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) { head = r as? HTTPURLResponse; completionHandler(.allow) }
        func urlSession(_ s: URLSession, dataTask t: URLSessionDataTask, didReceive d: Data) { body.append(d); if body.count > most { t.cancel() } }
        func urlSession(_ s: URLSession, task: URLSessionTask, didCompleteWithError e: Error?) { bad = body.count > most ? nil : e; done.signal() }
        func urlSession(_ s: URLSession, task: URLSessionTask, didReceive c: URLAuthenticationChallenge, completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) { if let t = c.protectionSpace.serverTrust, let l = SecTrustCopyCertificateChain(t) as? [SecCertificate] { issuer = l.dropFirst().compactMap { SecCertificateCopySubjectSummary($0) as String? }.joined(separator: ", ") }; completionHandler(.performDefaultHandling, nil) } }
    private static func ask(_ u: String, agent: String? = nil) -> Ask { let a = Ask(); guard let x = URL(string: u) else { a.bad = URLError(.badURL); return a }; let c = URLSessionConfiguration.ephemeral; c.timeoutIntervalForRequest = 8; c.timeoutIntervalForResource = 12; c.urlCache = nil; let s = URLSession(configuration: c, delegate: a, delegateQueue: nil); var q = URLRequest(url: x); if let g = agent { q.setValue(g, forHTTPHeaderField: "User-Agent") }; s.dataTask(with: q).resume(); a.done.wait(); s.finishTasksAndInvalidate(); return a }
    /// The addresses of a name, as this network gives them.
    static func names(_ n: String) -> [String]? { var h = addrinfo(), r: UnsafeMutablePointer<addrinfo>?; h.ai_socktype = SOCK_STREAM; let e = getaddrinfo(n, "443", &h, &r); if e == EAI_NONAME { return [] }; if e != 0 { return nil }; defer { freeaddrinfo(r) }; var l: [String] = [], i = r; while let a = i { var b = [CChar](repeating: 0, count: 65); if getnameinfo(a.pointee.ai_addr, a.pointee.ai_addrlen, &b, 65, nil, 0, NI_NUMERICHOST) == 0 { l.append(String(cString: b)) }; i = a.pointee.ai_next }; return l }

    private static func net() -> Dict {
        var rows: [Dict] = []; func say(_ k: String, _ ok: Int, _ s: String = "") { rows.append(["k": k, "ok": ok, "say": s]) }; let door = ask("http://captive.apple.com/hotspot-detect.html"), body = String(decoding: door.body, as: UTF8.self), free = body.contains("Success"); say("door", door.head == nil ? 0 : free ? 1 : -1); if free { let p = ask("http://detectportal.firefox.com/success.txt"); say("pages", p.head == nil ? 0 : String(decoding: p.body, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) == "success" ? 1 : -2) }
        var good = 0, who = ""; for (u, w) in [("https://www.google.com/generate_204", "GTS|WR|WE|GlobalSign"), ("https://cloudflare-dns.com/", ""), ("https://dns.quad9.net/", "")] { let a = ask(u); if let e = a.bad as? URLError, [.serverCertificateUntrusted, .serverCertificateHasUnknownRoot, .serverCertificateHasBadDate, .secureConnectionFailed].contains(e.code) { if who.isEmpty { who = "?" } } else if a.head != nil { if !w.isEmpty && !a.issuer.isEmpty && !w.split(separator: "|").contains(where: { a.issuer.contains($0) }) { who = a.issuer } else { good += 1 } } }; say("middle", !who.isEmpty && free ? -2 : good > 0 ? 1 : 0, who == "?" ? "" : who)
        let g = names("dns.google"), no = names("ehs-\(UUID().uuidString.lowercased().prefix(18)).com"); let lie = g?.first { !["8.8.8.8", "8.8.4.4", "2001:4860:4860::8888", "2001:4860:4860::8844", "64:ff9b::808:808", "64:ff9b::808:404"].contains($0) }; say("names", g == nil || g!.isEmpty ? 0 : lie != nil ? -2 : (no ?? []).isEmpty ? 1 : -1, lie.map { "dns.google → \($0)" } ?? ""); say("guard", state()["on"] as? Bool == true ? 1 : -1); return ["kind": door.head == nil && good == 0 ? "none" : Hub.one.wifi ? "wifi" : "mobile", "rows": rows, "at": Int64(Date().timeIntervalSince1970 * 1000)]
    }
    private static func phone() -> Dict {
        var rows: [Dict] = []; func say(_ k: String, _ ok: Int, _ s: String = "") { rows.append(["k": k, "ok": ok, "say": s]) }; let c = LAContext(); say("screen", c.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) ? 1 : -2); say("face", c.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) ? 1 : -1); let v = onMain { UIDevice.current.systemVersion }; say("patch", 0, "You have iOS \(v). Look in Settings, General, Software Update.")
        let broken = ["/Applications/Cydia.app", "/Applications/Sileo.app", "/var/jb", "/usr/sbin/sshd", "/bin/bash", "/etc/apt"].contains { FileManager.default.fileExists(atPath: $0) }; say("root", broken ? -2 : 1); return ["model": onMain { UIDevice.current.model }, "android": v, "rows": rows]
    }

    // MARK: behind a link. The same steps as Cloak.java
    private static func outside(_ h: String) -> Bool? { guard let l = names(h) else { return nil }; if l.isEmpty { return nil }; for a in l { let b = a.split(separator: ".").compactMap { Int($0) }; if b.count == 4 { if b[0] == 10 || b[0] == 127 || b[0] == 0 || b[0] >= 224 || (b[0] == 192 && b[1] == 168) || (b[0] == 172 && (16...31).contains(b[1])) || (b[0] == 169 && b[1] == 254) || (b[0] == 100 && (64...127).contains(b[1])) { return false } } else { let s = a.lowercased(); if s == "::1" || s == "::" || s.hasPrefix("fe8") || s.hasPrefix("fe9") || s.hasPrefix("fea") || s.hasPrefix("feb") || s.hasPrefix("fc") || s.hasPrefix("fd") || s.hasPrefix("ff") { return false } } }; return true }
    private static func first(_ p: String, _ s: String) -> String? { guard let r = try? NSRegularExpression(pattern: p, options: [.caseInsensitive]), let m = r.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)), m.numberOfRanges > 1, let x = Range(m.range(at: 1), in: s) else { return nil }; return String(s[x]) }
    static func peek(_ start: String) -> Dict {
        var way: [String] = [], o: Dict = [:], u = start; func end(_ k: String, _ v: Any) -> Dict { o[k] = v; o["way"] = way; return o }
        for i in 0..<8 { way.append(u); guard let x = URL(string: u), let h = x.host else { return end("silent", true) }; if x.scheme != "http" && x.scheme != "https" { return end("other", x.scheme ?? "") }; guard let out = outside(h) else { return end("nowhere", true) }; if !out { return end("home", true) }; let a = ask(u, agent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"); if let e = a.bad as? URLError { if [.serverCertificateUntrusted, .serverCertificateHasUnknownRoot, .serverCertificateHasBadDate, .secureConnectionFailed].contains(e.code) { return end("broken", true) }; if a.head == nil { return end("silent", true) } }; guard let r = a.head else { return end("silent", true) }
            if (300..<400).contains(r.statusCode), let l = r.value(forHTTPHeaderField: "Location"), let n = URL(string: l, relativeTo: x)?.absoluteURL { u = n.absoluteString; continue }; o["status"] = r.statusCode; let t = r.value(forHTTPHeaderField: "Content-Type") ?? ""; if let f = r.value(forHTTPHeaderField: "Content-Disposition"), f.lowercased().contains("attachment") { o["file"] = first("filename\\*?=(?:utf-8'')?\"?([^\";]+)", f) ?? "file" }
            if t.contains("html") { let p = String(decoding: a.body, as: UTF8.self); if i < 7, let j = first("http-equiv\\s*=\\s*[\"']?refresh[\"']?[^>]*url\\s*=\\s*[\"']?([^\"'>\\s]+)", p), !p.lowercased().contains("<noscript"), let n = URL(string: j.replacingOccurrences(of: "&amp;", with: "&"), relativeTo: x)?.absoluteURL { u = n.absoluteString; continue }; if let s = first("<title[^>]*>([^<]{1,200})", p) { o["title"] = s.trimmingCharacters(in: .whitespacesAndNewlines) }; if p.range(of: "type\\s*=\\s*[\"']?password", options: [.regularExpression, .caseInsensitive]) != nil { o["secret"] = true }; if let s = first("<form[^>]*action\\s*=\\s*[\"']?(https?://[^\"'\\s>]+)", p), let k = URL(string: s)?.host { o["sends"] = k } }; o["way"] = way; return o }
        return end("loop", true)
    }
}
