import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

typealias Dict = [String: Any]

/// What went wrong, in words for the person.
struct Fault: LocalizedError { var text: String; var status = 0; var off = false; var changed = false; var errorDescription: String? { text }
    static let gone = Fault(text: "Your box does not answer.", off: true) }

func parse(_ d: Data) -> Dict { (try? JSONSerialization.jsonObject(with: d)) as? Dict ?? [:] }
func bytes(_ v: Any) -> Data { (try? JSONSerialization.data(withJSONObject: v)) ?? Data("{}".utf8) }
func whole(_ v: Any?) -> Int64 { (v as? NSNumber)?.int64Value ?? 0 }

/// The way to the box: at home with its own certificate, kept by its fingerprint; away through TapTap with this phone's own key. The same rules as Net.java.
final class Net: NSObject, URLSessionDataDelegate {
    struct Res { var status = 0; var body = Data(); var head: HTTPURLResponse?; var json: Dict { parse(body) } }
    private let g: (String) -> String, set: (String, String) -> Void, agent: String
    var ear: ((String) -> Void)?
    private(set) var line = "off"
    private var fine = -1e9, soft = 0
    private let turn = NSRecursiveLock()
    private lazy var session: URLSession = { let c = URLSessionConfiguration.ephemeral; c.httpShouldSetCookies = false; c.httpCookieAcceptPolicy = .never; c.httpCookieStorage = nil; c.urlCache = nil; c.httpMaximumConnectionsPerHost = 6; return URLSession(configuration: c, delegate: self, delegateQueue: nil) }()
    private let lock = NSLock()
    private var jobs: [Int: Job] = [:]

    init(agent: String, get: @escaping (String) -> String, set: @escaping (String, String) -> Void) { self.agent = agent; self.g = get; self.set = set; super.init() }
    var near: String { g("near") }
    var away: String { g("away") }
    var isIn: Bool { !g("user").isEmpty && !g("c.ehs_session").isEmpty }
    var known: Bool { !near.isEmpty || !away.isEmpty }
    func keep(_ k: String) -> String { g(k) }
    private var now: Double { ProcessInfo.processInfo.systemUptime }

    // MARK: one request, with pieces handed on as they come
    final class Job { var pin: String?; var catching = false; var seen = ""; var res = Res(); var error: Error?; let done = DispatchSemaphore(value: 0); var onHead: ((HTTPURLResponse) -> Void)?; var onData: ((Data) -> Void)?; var onEnd: ((Error?) -> Void)? }
    func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    private func job(_ t: URLSessionTask) -> Job? { lock.lock(); defer { lock.unlock() }; return jobs[t.taskIdentifier] }
    func urlSession(_ s: URLSession, dataTask: URLSessionDataTask, didReceive r: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) { if let j = job(dataTask), let h = r as? HTTPURLResponse { j.res.head = h; j.res.status = h.statusCode; j.onHead?(h) }; completionHandler(.allow) }
    func urlSession(_ s: URLSession, dataTask: URLSessionDataTask, didReceive d: Data) { guard let j = job(dataTask) else { return }; if let f = j.onData { f(d) } else { j.res.body.append(d) } }
    func urlSession(_ s: URLSession, task: URLSessionTask, didCompleteWithError e: Error?) { guard let j = job(task) else { return }; lock.lock(); jobs[task.taskIdentifier] = nil; lock.unlock(); j.error = e; j.onEnd?(e); j.done.signal() }
    #if canImport(Security)
    func urlSession(_ s: URLSession, task: URLSessionTask, didReceive c: URLAuthenticationChallenge, completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard c.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust, let t = c.protectionSpace.serverTrust, let j = job(task), j.pin != nil || j.catching else { return completionHandler(.performDefaultHandling, nil) }
        guard let chain = SecTrustCopyCertificateChain(t) as? [SecCertificate], let leaf = chain.first else { return completionHandler(.cancelAuthenticationChallenge, nil) }
        j.seen = sha256(SecCertificateCopyData(leaf) as Data); if let p = j.pin, p != j.seen { completionHandler(.cancelAuthenticationChallenge, nil) } else { completionHandler(.useCredential, URLCredential(trust: t)) }
    }
    #endif
    @discardableResult private func go(_ q: URLRequest, _ j: Job) -> URLSessionDataTask { let t = session.dataTask(with: q); lock.lock(); jobs[t.taskIdentifier] = j; lock.unlock(); t.resume(); return t }
    private func wait(_ q: URLRequest, _ j: Job) throws -> Res { go(q, j); j.done.wait(); if let e = j.error { throw e }; return j.res }

    private func cookies(_ far: Bool) -> String { var s: [String] = []; for k in ["ehs_session", "ehs_csrf"] where !g("c." + k).isEmpty { s.append("\(k)=\(g("c." + k))") }; if far { if !g("door").isEmpty { s.append("__Host-ehs_door=\(g("door"))") }; if !g("knock").isEmpty { s.append("__Host-ehs_knock=\(g("knock"))") } }; return s.joined(separator: "; ") }
    func allCookies() -> [(String, String)] { cookies(line == "away").components(separatedBy: "; ").compactMap { let p = $0.split(separator: "=", maxSplits: 1); return p.count == 2 ? (String(p[0]), String(p[1])) : nil } }
    private func taste(_ r: Res, _ far: Bool) {
        guard let h = r.head, let u = h.url else { return }; var f: [String: String] = [:]; for (k, v) in h.allHeaderFields { if let k = k as? String, let v = v as? String { f[k] = v } }
        for c in HTTPCookie.cookies(withResponseHeaderFields: f, for: u) { if c.name == "ehs_session" || c.name == "ehs_csrf" { set("c." + c.name, c.value == "\"\"" ? "" : c.value) } else if far && c.name == "__Host-ehs_door" && !c.value.isEmpty { set("door", c.value) } else if far && c.name == "__Host-ehs_knock" { set("knock", c.value) } }
    }
    private func request(_ base: String, _ method: String, _ path: String, _ wait: Double) throws -> URLRequest {
        guard let u = URL(string: base + path) else { throw Fault(text: "That address is not possible.") }; var q = URLRequest(url: u, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: wait); q.httpMethod = method; q.httpShouldHandleCookies = false; q.setValue(agent, forHTTPHeaderField: "User-Agent"); q.setValue("application/json", forHTTPHeaderField: "Accept")
        let k = cookies(base == away); if !k.isEmpty { q.setValue(k, forHTTPHeaderField: "Cookie") }; if method != "GET" && method != "HEAD" { q.setValue(g("c.ehs_csrf"), forHTTPHeaderField: "X-CSRFToken"); q.setValue(base + "/", forHTTPHeaderField: "Referer") }; return q
    }
    private func job(for base: String) -> Job { let j = Job(); if base != away && !g("pin").isEmpty { j.pin = g("pin") }; return j }
    private func ask(_ base: String, _ method: String, _ path: String, body: Data? = nil, type: String = "application/json", wait w: Double = 90) throws -> Res { var q = try request(base, method, path, w); if let b = body { q.httpBody = b; q.setValue(type, forHTTPHeaderField: "Content-Type") }; let r = try wait(q, job(for: base)); taste(r, base == away); return r }

    // MARK: near, away, or off
    private func turned(_ l: String) { if l != line { line = l; ear?(l) } }
    func again() { fine = -1e9; soft = 0 }
    private func probe(_ b: String, _ w: Double) -> Int { do { let r = try ask(b, "GET", "/api/v1/desktop/hello", wait: w); let j = r.json, a = g("aid"), x = j["aid"] as? String ?? ""; return r.status == 200 && j["app"] as? String == "easyhotspot" && (a.isEmpty || x.isEmpty || a == x) ? 1 : -1 } catch { return (error as? URLError)?.code == .timedOut ? 0 : -1 } }
    /// Where the box answers now. A busy box that answers late is not gone: that takes two misses.
    func base() throws -> String {
        turn.lock(); defer { turn.unlock() }; if now - fine < 20 { if line == "off" { if now - fine < 4 { throw Fault.gone } } else { return line == "near" ? near : away } }
        let n = near.isEmpty ? -1 : probe(near, line == "near" ? 9 : 4); if n == 1 { fine = now; soft = 0; turned("near"); return near }; if n == 0 && line == "near" && soft == 0 { soft = 1; return near }
        if !away.isEmpty && !g("door").isEmpty && probe(away, 15) == 1 { fine = now; soft = 0; turned("away"); return away }; fine = now; turned("off"); throw Fault.gone
    }
    func call(_ method: String, _ path: String, _ body: Dict? = nil) throws -> Res { try raw(method, path, body.map { bytes($0) }, "application/json") }
    func raw(_ method: String, _ path: String, _ body: Data?, _ type: String, wait w: Double = 90) throws -> Res { let b = try base(); do { let r = try ask(b, method, path, body: body, type: type, wait: w); fine = now; return r } catch { again(); let q = try base(); if method == "GET" { return try ask(q, method, path, wait: w) }; throw error } }
    /// For pictures and films: handed on piece by piece. Call from behind. → how to stop it
    func stream(_ path: String, range: String?, head: @escaping (HTTPURLResponse) -> Void, data: @escaping (Data) -> Void, end: @escaping (Error?) -> Void) throws -> () -> Void { let b = try base(); var q = try request(b, "GET", path, 60); q.setValue("*/*", forHTTPHeaderField: "Accept"); if let r = range { q.setValue(r, forHTTPHeaderField: "Range") }; let j = job(for: b); j.onHead = head; j.onData = data; j.onEnd = end; let t = go(q, j); return { t.cancel() } }

    static func said(_ r: Res) -> String { let e = r.json["error"] as? String ?? ""; if e == "module_off" { return "The file server is switched off on this box. An admin switches it on under System, Modules." }; if !e.isEmpty { return e }; if r.status == 401 || r.status == 302 { return "Sign in again." }; if (502...504).contains(r.status) { return "The box is starting or repairing itself. Try again in a minute." }; return "The box could not do that (\(r.status))." }
    @discardableResult static func ok(_ r: Res) throws -> Res { if r.status >= 300 { throw Fault(text: said(r), status: r.status) }; return r }

    // MARK: the first time: which box
    private static func clean(_ s: String) -> String { var h = s.trimmingCharacters(in: .whitespacesAndNewlines); if let r = h.range(of: "://") { h = String(h[r.upperBound...]) }; if let i = h.firstIndex(of: "/") { h = String(h[..<i]) }; return h.range(of: "^([A-Za-z0-9.\\-]{1,200}|\\[[0-9a-fA-F:]+\\])(:[0-9]{1,5})?$", options: .regularExpression) != nil ? h : "" }
    func meet(_ host: String, fresh: Bool) throws -> Dict {
        let h = Net.clean(host); if h.isEmpty { throw Fault(text: "That is not an address.") }; let b = "https://" + h, hello = "/api/v1/desktop/hello"
        if let q = try? request(b, "GET", hello, 12), let r = try? wait(q, Job()) { taste(r, b == away)
            if r.status == 401 && String(decoding: r.body, as: UTF8.self).contains("has no key") { if b != away { forget(); set("away", b) }; again(); if !g("door").isEmpty && probe(b, 15) == 1 { return ["name": g("name"), "away": true, "door": false] }; return ["name": "Your box", "away": true, "door": true] }
            if r.status == 200 && r.json["app"] as? String == "easyhotspot" { return try take(r.json, b, "", fresh) } }
        let j = Job(); j.catching = true; var d: Dict = [:], use = b; if let q = try? request(b, "GET", hello, 12), let r = try? wait(q, j), r.status == 200 { d = r.json }; if d.isEmpty, let q = try? request("http://" + h, "GET", hello, 12), let r = try? wait(q, Job()), r.status == 200 { d = r.json; use = "http://" + h }
        if d["app"] as? String != "easyhotspot" { throw Fault(text: "No EasyHotSpot box answers there.") }; if d["new"] as? Bool == true { throw Fault(text: "This box is new. Open it in a browser first and finish its first steps.") }
        if use.hasPrefix("http:") && d["https"] as? Bool == true { throw Fault(text: "The safe line of this box does not answer. Try again in a minute.") }; let fp = d["fp"] as? String ?? ""; if !j.seen.isEmpty && !fp.isEmpty && fp != j.seen { throw Fault(text: "Somebody stands between this phone and the box. Do not sign in on this network.") }
        return try take(d, use, use.hasPrefix("http:") ? "" : j.seen, fresh)
    }
    private func take(_ j: Dict, _ b: String, _ fp: String, _ fresh: Bool) throws -> Dict { let aid = j["aid"] as? String ?? "", had = g("aid"), same = !aid.isEmpty && aid == had; if !fresh && !g("pin").isEmpty && g("pin") != fp && (same || b == near) { throw Fault(text: "Another certificate answers there.", changed: true) }; if !same && !(had.isEmpty && !away.isEmpty && near.isEmpty) { forget() }; set("near", b); set("pin", fp); set("aid", aid); set("name", j["name"] as? String ?? ""); again(); return ["name": g("name"), "door": false, "away": false] }
    /// The box was seen on this network under another address.
    func moved(_ aid: String, _ from: String, _ fp: String) { if !aid.isEmpty && aid == g("aid") && !fp.isEmpty && (g("pin") == fp || g("pin").isEmpty) { let b = "https://" + from; if b != near { set("near", b); set("pin", fp); again() } } }
    func forget() { for k in ["near", "pin", "aid", "name", "away", "door", "knock", "user", "username", "c.ehs_session", "c.ehs_csrf", "until"] { set(k, "") }; line = "off"; again() }

    private func form(_ b: String, _ path: String, _ kv: [(String, String)] = []) throws -> Res { var ok = CharacterSet.alphanumerics; ok.insert(charactersIn: "-._~"); let s = kv.map { "\($0.0)=\($0.1.addingPercentEncoding(withAllowedCharacters: ok) ?? "")" }.joined(separator: "&"); return try ask(b, "POST", path, body: Data(s.utf8), type: "application/x-www-form-urlencoded", wait: 30) }
    func knock(_ name: String) throws -> Int { _ = try ask(away, "GET", "/outside/door/", wait: 20); let r = try form(away, "/outside/door/knock/", [("name", name)]); try Net.ok(r); return Int(whole(r.json["number"])) }
    func knocked() throws { for _ in 0..<110 { Thread.sleep(forTimeInterval: 2); guard let j = try? form(away, "/outside/door/wait/").json else { continue }; if j["in"] as? Bool == true { again(); return }; let s = j["state"] as? String; if s == "no" { throw Fault(text: "They did not let you in.") }; if s == "gone" { break } }; throw Fault(text: "Nobody came to the door. Knock again.") }

    func login(_ user: String, _ password: String) throws {
        let r = try Net.ok(call("POST", "/api/v1/desktop/login", ["username": user, "password": password])); guard let e = r.json["enter"] as? String, e.hasPrefix("/desktop/enter/") else { throw Fault(text: "The box answered oddly.") }; set("c.ehs_session", ""); _ = try raw("GET", e, nil, "", wait: 30); if g("c.ehs_session").isEmpty { throw Fault(text: "The box did not let this phone in.") }
        let q = try call("GET", "/api/v1/pocket/hello"); if q.status == 404 && q.json["error"] == nil { set("c.ehs_session", ""); throw Fault(text: "Your password is right. But this box does not have the part for this app yet. Open System, Updates on the box, install the newest update, and sign in again.", status: 404) }; if q.status == 500 { set("c.ehs_session", ""); throw Fault(text: "Your password is right. But the part for this app has a fault on the box (500). Install the newest update under System, Updates, and sign in again.", status: 500) }
        let h = try Net.ok(q).json, u = h["user"] as? Dict ?? [:], b = h["box"] as? Dict ?? [:]; set("username", user); let n = u["name"] as? String ?? ""; set("user", n.isEmpty ? user : n); if let n = b["name"] as? String, !n.isEmpty { set("name", n) }; if g("aid").isEmpty { set("aid", b["aid"] as? String ?? ""); if near.isEmpty { set("pin", b["fp"] as? String ?? "") } }; key("iPhone")
    }
    /// At the box: this phone's own key for the way through TapTap.
    func key(_ name: String) { guard line == "near" || (line == "away" && g("until").isEmpty), let b = try? base(), let r = try? form(b, "/api/v1/desktop/away", [("name", name), ("have", g("door"))]), r.status == 200, let u = r.json["url"] as? String, u.hasPrefix("https://") else { return }; set("away", u); set("door", r.json["key"] as? String ?? ""); set("until", r.json["until"] as? String ?? "") }
    func leave() { if let b = try? base() { if !g("door").isEmpty { _ = try? form(b, "/api/v1/desktop/away", [("drop", g("door"))]) }; _ = try? form(b, "/logout/") }; for k in ["c.ehs_session", "c.ehs_csrf", "user", "door", "until"] { set(k, "") } }

    // MARK: files go up in pieces, and go on where they broke off
    func put(_ file: URL, _ meta: Dict, step: ((Int64) throws -> Void)? = nil) throws -> Dict {
        let f = try FileHandle(forReadingFrom: file); defer { try? f.close() }; let size = Int64(try f.seekToEnd()); var m = meta; m["size"] = size; var r = try Net.ok(call("POST", "/api/v1/files/uploads", m)); guard let id = (r.json["upload"] as? Dict)?["id"] as? String else { throw Fault(text: "The box answered oddly.") }; if size == 0, let d = r.json["file"] as? Dict { return d }; var at: Int64 = 0, bad = 0
        while at < size { do { try step?(at); try f.seek(toOffset: UInt64(at)); let d = try f.read(upToCount: line == "near" ? 4_194_304 : 786_432) ?? Data(); if d.isEmpty { throw Fault(text: "The file changed meanwhile.") }; let p = try raw("PUT", "/api/v1/files/uploads/\(id)?offset=\(at)", d, "application/octet-stream", wait: 120); if p.status == 409 { at = whole((try Net.ok(call("GET", "/api/v1/files/uploads/\(id)")).json["upload"] as? Dict)?["received"]); bad += 1; if bad > 8 { throw Fault(text: "The box did not take it.") }; continue }; try Net.ok(p); at += Int64(d.count); bad = 0 }
            catch let e where !(e is Fault) || (e as! Fault).off { bad += 1; if bad > 6 { throw e }; Thread.sleep(forTimeInterval: 1.5 * Double(bad)); if let g = try? call("GET", "/api/v1/files/uploads/\(id)"), g.status == 200 { at = whole((g.json["upload"] as? Dict)?["received"]) } } }
        try step?(size); for _ in 0..<400 { r = try Net.ok(call("POST", "/api/v1/files/uploads/\(id)/finish", [:])); if (r.json["upload"] as? Dict)?["state"] as? String != "processing" { guard let d = r.json["file"] as? Dict else { throw Fault(text: "The box did not keep the file.") }; return d }; Thread.sleep(forTimeInterval: 2) }; throw Fault(text: "The box takes too long.")
    }
}
