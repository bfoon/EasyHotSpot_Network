import Foundation
import QuickLook
import UIKit
import UniformTypeIdentifiers
import WebKit

/// The window: the same screens as on Android and in the browser, from inside the app. Nothing from outside ever opens in it.
final class Main: UIViewController, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate, UIDocumentPickerDelegate, UIImagePickerControllerDelegate, UINavigationControllerDelegate, QLPreviewControllerDataSource {
    private var web: WKWebView!
    private let serve = Serve(), work = DispatchQueue(label: "bridge", qos: .userInitiated, attributes: .concurrent)
    private var ready = false, preview: URL?, picked: ((URL?) -> Void)?
    var given: [URL] = [], text = "", go = "", opened = Date.distantPast
    private var bg: UIColor { Hub.one.app == "photos" ? UIColor(red: 0.047, green: 0.063, blue: 0.059, alpha: 1) : Hub.one.app == "protect" ? UIColor(red: 0.082, green: 0.067, blue: 0.055, alpha: 1) : Hub.one.app == "chat" ? UIColor { $0.userInterfaceStyle == .dark ? UIColor(red: 0.059, green: 0.067, blue: 0.133, alpha: 1) : UIColor(red: 0.933, green: 0.941, blue: 0.965, alpha: 1) } : Hub.one.app == "meet" ? UIColor { $0.userInterfaceStyle == .dark ? UIColor(red: 0.067, green: 0.082, blue: 0.043, alpha: 1) : UIColor(red: 0.945, green: 0.957, blue: 0.918, alpha: 1) } : UIColor { $0.userInterfaceStyle == .dark ? UIColor(red: 0.055, green: 0.082, blue: 0.071, alpha: 1) : UIColor(red: 0.953, green: 0.961, blue: 0.941, alpha: 1) } }
    override var preferredStatusBarStyle: UIStatusBarStyle { ["files", "chat", "meet"].contains(Hub.one.app) ? .default : .lightContent }

    override func viewDidLoad() {
        super.viewDidLoad(); Hub.one.page = self; let c = WKWebViewConfiguration(); c.setURLSchemeHandler(serve, forURLScheme: "ehs"); c.allowsInlineMediaPlayback = true; c.mediaTypesRequiringUserActionForPlayback = []
        c.userContentController.add(Weak(self), name: "Ehs"); c.userContentController.addUserScript(WKUserScript(source: "window.Ehs={ask:(i,o,j)=>window.webkit.messageHandlers.Ehs.postMessage([i,o,j])};", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = WKWebView(frame: view.bounds, configuration: c); web.autoresizingMask = [.flexibleWidth, .flexibleHeight]; web.navigationDelegate = self; web.uiDelegate = self; web.scrollView.contentInsetAdjustmentBehavior = .never; web.scrollView.isScrollEnabled = false; web.isOpaque = false; web.backgroundColor = bg; view.backgroundColor = bg; view.addSubview(web); web.load(URLRequest(url: URL(string: "ehs://app/")!)); serve.tidy()
    }
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) { decisionHandler(a.request.url?.absoluteString == "ehs://app/" ? .allow : .cancel) }
    /// The microphone and the camera, for a voice or a call in EHS Chat, and to listen to a meeting. iOS itself asks the person the first time.
    func webView(_ w: WKWebView, requestMediaCapturePermissionFor o: WKSecurityOrigin, initiatedByFrame f: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(["chat", "meet"].contains(Hub.one.app) && f.isMainFrame ? .grant : .deny) }
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { ready = true }
    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { ready = false; w.load(URLRequest(url: URL(string: "ehs://app/")!)) }
    func forget() { serve.forget() }

    // MARK: to the page, and from it
    func told(_ name: String, _ v: Dict) { guard ready else { return }; web.evaluateJavaScript("window.ehsTold&&ehsTold('\(name)',\(js(v)))") }
    private func js(_ v: Any) -> String { String(decoding: bytes(v), as: UTF8.self).replacingOccurrences(of: "\u{2028}", with: "\\u2028").replacingOccurrences(of: "\u{2029}", with: "\\u2029") }
    func userContentController(_ u: WKUserContentController, didReceive m: WKScriptMessage) {
        guard m.frameInfo.isMainFrame, let a = m.body as? [Any], a.count == 3, let id = a[0] as? Int, let op = a[1] as? String, let j = a[2] as? String else { return }; let d = parse(Data(j.utf8))
        work.async { var ok = true, r: Dict = [:]; do { r = try Bridge.go(op, d, self) } catch { ok = false; let f = error as? Fault; r = ["error": f?.text ?? error.localizedDescription, "off": f?.off ?? false, "changed": f?.changed ?? false, "status": f?.status ?? 0] }; main { self.web.evaluateJavaScript("ehsBack(\(id),\(ok),\(self.js(r)))") } }
    }
    private final class Weak: NSObject, WKScriptMessageHandler { weak var m: Main?; init(_ m: Main) { self.m = m }; func userContentController(_ u: WKUserContentController, didReceive x: WKScriptMessage) { m?.userContentController(u, didReceive: x) } }

    // MARK: questions of iOS: asked from behind, answered here
    private var top: UIViewController { var v: UIViewController = self; while let p = v.presentedViewController { v = p }; return v }
    func show(_ v: UIViewController) { main { v.popoverPresentationController?.sourceView = self.view; v.popoverPresentationController?.sourceRect = CGRect(x: self.view.bounds.midX, y: self.view.bounds.maxY - 80, width: 1, height: 1); self.top.present(v, animated: true) } }
    func share(_ things: [Any]) { main { self.show(UIActivityViewController(activityItems: things, applicationActivities: nil)) } }
    func look(_ u: URL) { main { self.preview = u; let q = QLPreviewController(); q.dataSource = self; self.show(q) } }
    func numberOfPreviewItems(in c: QLPreviewController) -> Int { preview == nil ? 0 : 1 }
    func previewController(_ c: QLPreviewController, previewItemAt i: Int) -> QLPreviewItem { preview! as NSURL }
    private func pick(_ v: @escaping () -> UIViewController) -> URL? { let w = DispatchSemaphore(value: 0); var r: URL?; main { self.picked = { r = $0; w.signal() }; self.show(v()) }; w.wait(); return r }
    private func got(_ u: URL?) { let p = picked; picked = nil; p?(u) }
    func camera() -> URL? { guard onMain({ UIImagePickerController.isSourceTypeAvailable(.camera) }) else { return nil }; return pick { let p = UIImagePickerController(); p.sourceType = .camera; p.delegate = self; return p } }
    func folder() -> URL? { pick { let p = UIDocumentPickerViewController(forOpeningContentTypes: [.folder]); p.delegate = self; return p } }
    func documentPicker(_ c: UIDocumentPickerViewController, didPickDocumentsAt u: [URL]) { got(u.first) }
    func documentPickerWasCancelled(_ c: UIDocumentPickerViewController) { got(nil) }
    func imagePickerControllerDidCancel(_ p: UIImagePickerController) { p.dismiss(animated: true); got(nil) }
    func imagePickerController(_ p: UIImagePickerController, didFinishPickingMediaWithInfo i: [UIImagePickerController.InfoKey: Any]) { p.dismiss(animated: true); guard let m = i[.originalImage] as? UIImage, let d = m.upright().jpegData(compressionQuality: 0.92) else { return got(nil) }; let u = Hub.one.fresh("page.jpg"); try? d.write(to: u); got(u) }
    /// Another app gave a file, or a link.
    func take(_ u: URL) { if u.scheme == "easyprotect" { text = URLComponents(url: u, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "u" }?.value ?? ""; told("given", [:]); return }; guard u.isFileURL else { return }; let s = u.startAccessingSecurityScopedResource(); defer { if s { u.stopAccessingSecurityScopedResource() } }; let t = Hub.one.fresh(u.lastPathComponent); if (try? FileManager.default.copyItem(at: u, to: t)) != nil { given.append(t); if u.path.contains("/Inbox/") { try? FileManager.default.removeItem(at: u) }; told("incoming", ["files": given.map { ["name": $0.lastPathComponent] }]) } }
}
extension UIImage {
    func upright() -> UIImage { if imageOrientation == .up { return self }; let f = UIGraphicsImageRendererFormat.default(); f.scale = 1; return UIGraphicsImageRenderer(size: CGSize(width: size.width * scale, height: size.height * scale), format: f).image { _ in draw(in: CGRect(x: 0, y: 0, width: size.width * scale, height: size.height * scale)) } }
    func fit(_ px: CGFloat) -> UIImage { let m = max(size.width * scale, size.height * scale), k = min(1, px / m), s = CGSize(width: size.width * scale * k, height: size.height * scale * k), f = UIGraphicsImageRendererFormat.default(); f.scale = 1; return UIGraphicsImageRenderer(size: s, format: f).image { _ in draw(in: CGRect(origin: .zero, size: s)) } }
}

/// What the screens load: themselves from inside the app, answers and files of the box, pictures of the phone.
final class Serve: NSObject, WKURLSchemeHandler {
    private static let CSP = "default-src ehs:; script-src ehs:; style-src ehs: 'unsafe-inline'; img-src ehs: blob: data:; media-src ehs: blob: data:; font-src ehs: data: blob:; connect-src ehs: blob: data:; worker-src ehs: blob:; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"
    private let q = DispatchQueue(label: "serve", qos: .userInitiated, attributes: .concurrent), seen = Hub.one.folder("seen", cache: true)
    private var live: [ObjectIdentifier: () -> Void] = [:]          // touched on the main thread only
    static var shot: URL?
    func webView(_ w: WKWebView, start t: WKURLSchemeTask) { let id = ObjectIdentifier(t); live[id] = {}; guard let u = t.request.url else { return fail(t) }; let r = t.request.value(forHTTPHeaderField: "Range"); q.async { self.answer(t, id, u, r) } }
    func webView(_ w: WKWebView, stop t: WKURLSchemeTask) { let id = ObjectIdentifier(t); let f = live[id]; live[id] = nil; f?() }
    /// Only while the page still wants it: iOS ends the app otherwise.
    private func say(_ t: WKURLSchemeTask, _ id: ObjectIdentifier, _ f: @escaping () -> Void) { main { if self.live[id] != nil { f() } } }
    private func fail(_ t: WKURLSchemeTask) { let id = ObjectIdentifier(t); say(t, id) { t.didFailWithError(URLError(.fileDoesNotExist)); self.live[id] = nil } }
    private func send(_ t: WKURLSchemeTask, _ id: ObjectIdentifier, _ st: Int, _ type: String, _ d: Data, _ more: [String: String] = [:]) { var h = more; h["Content-Type"] = type; h["Content-Length"] = String(d.count); h["X-Content-Type-Options"] = "nosniff"; guard let u = t.request.url, let r = HTTPURLResponse(url: u, statusCode: st, httpVersion: "HTTP/1.1", headerFields: h) else { return fail(t) }; say(t, id) { t.didReceive(r); t.didReceive(d); t.didFinish(); self.live[id] = nil } }
    private func no(_ t: WKURLSchemeTask, _ id: ObjectIdentifier, _ st: Int, off: Bool = false) { send(t, id, st, "application/json", Data("{\"error\":\"It is not there.\"}".utf8), off ? ["X-Off": "1"] : [:]) }
    static func mime(_ n: String) -> String { UTType(filenameExtension: (n as NSString).pathExtension)?.preferredMIMEType ?? "application/octet-stream" }

    private func answer(_ t: WKURLSchemeTask, _ id: ObjectIdentifier, _ u: URL, _ range: String?) {
        let p = u.path; if p.hasPrefix("/box/") { return box(t, id, String(u.absoluteString.dropFirst("ehs://app/box".count)), range) }
        if p == "/phone/shot", let s = Serve.shot, let d = try? Data(contentsOf: s) { return send(t, id, 200, "image/jpeg", d) }
        if p.hasPrefix("/phone/thumb/") || p.hasPrefix("/phone/full/") { let ref = u.lastPathComponent, full = p.hasPrefix("/phone/full/"); if full, let f = Gallery.one.film(ref) { return file(t, id, f, "video/mp4", range) }; if let d = Gallery.one.picture(ref, full ? 2400 : 360) { return send(t, id, 200, "image/jpeg", d, ["Cache-Control": "max-age=86400"]) }; return no(t, id, 404) }
        if p == "/phone/path" || p == "/phone/small", let x = URLComponents(url: u, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "p" })?.value, let f = try? Disk.one.inside(x) { if p == "/phone/small" { if let d = Disk.small(f) { return send(t, id, 200, "image/jpeg", d) }; return no(t, id, 404) }; var m = Serve.mime(f.lastPathComponent); if !(m.hasPrefix("image/") && !m.contains("svg") || m.hasPrefix("video/") || m.hasPrefix("audio/") || m == "application/pdf") { m = "text/plain" }; return file(t, id, f, m, range) }
        let n = p == "/" ? "index.html" : String(p.dropFirst()); guard !n.contains(".."), let f = Bundle.main.resourceURL?.appendingPathComponent("web").appendingPathComponent(n), let d = try? Data(contentsOf: f) else { return no(t, id, 404) }
        let m = ["js": "text/javascript", "css": "text/css", "html": "text/html", "png": "image/png", "webp": "image/webp"][f.pathExtension] ?? "application/octet-stream"; send(t, id, 200, m, d, n == "index.html" ? ["Content-Security-Policy": Serve.CSP] : [:])
    }
    private func box(_ t: WKURLSchemeTask, _ id: ObjectIdentifier, _ path: String, _ range: String?) {
        guard path.hasPrefix("/api/v1/") || path.hasPrefix("/f/sign/") || path.hasPrefix("/files/flows/") else { return no(t, id, 403) }; let small = path.contains("/thumb"), k = seen.appendingPathComponent(sha256(Data((Hub.one.net.keep("aid") + "|" + Hub.one.net.keep("username") + "|" + path).utf8))); if small, let d = try? Data(contentsOf: k) { return send(t, id, 200, "image/webp", d, ["Cache-Control": "max-age=86400"]) }
        var got = Data(), st = 0
        do { let stop = try Hub.one.net.stream(path, range: range, head: { h in st = h.statusCode; if small { return }; var f: [String: String] = ["X-Content-Type-Options": "nosniff"]; for n in ["Content-Range", "Accept-Ranges", "Content-Length"] { if let v = h.value(forHTTPHeaderField: n) { f[n] = v } }; if h.value(forHTTPHeaderField: "Content-Encoding") != nil { f["Content-Length"] = nil }; var m = (h.value(forHTTPHeaderField: "Content-Type") ?? "application/octet-stream").components(separatedBy: ";")[0]; if m == "text/html" || (m.contains("svg") && !path.contains("qr.svg")) { m = "text/plain" }; f["Content-Type"] = m; let s = (300..<400).contains(st) ? 401 : st; if let u = t.request.url, let r = HTTPURLResponse(url: u, statusCode: s, httpVersion: "HTTP/1.1", headerFields: f) { self.say(t, id) { t.didReceive(r) } } }, data: { d in if small { got.append(d) } else { self.say(t, id) { t.didReceive(d) } } }, end: { e in if small { if e == nil && st == 200 { try? got.write(to: k); self.send(t, id, 200, "image/webp", got, ["Cache-Control": "max-age=86400"]) } else { self.no(t, id, st == 0 ? 503 : st) } } else if st == 0 { self.no(t, id, 503, off: true) } else { self.say(t, id) { if let e = e { t.didFailWithError(e) } else { t.didFinish() }; self.live[id] = nil } } }); main { if self.live[id] != nil { self.live[id] = stop } else { stop() } } }
        catch { no(t, id, 503, off: true) }
    }
    private func file(_ t: WKURLSchemeTask, _ id: ObjectIdentifier, _ f: URL, _ type: String, _ range: String?) {
        guard let h = try? FileHandle(forReadingFrom: f), let end = try? h.seekToEnd() else { return no(t, id, 404) }; defer { try? h.close() }; let size = Int64(end); var a: Int64 = 0, z = size - 1, st = 200; var head = ["Content-Type": type, "Accept-Ranges": "bytes"]; if let r = range, r.hasPrefix("bytes=") { let p = r.dropFirst(6).split(separator: "-", omittingEmptySubsequences: false); a = Int64(p.first ?? "") ?? 0; if p.count > 1, let x = Int64(p[1]) { z = min(z, x) }; if a > z { return no(t, id, 416) }; st = 206; head["Content-Range"] = "bytes \(a)-\(z)/\(size)" }; head["Content-Length"] = String(z - a + 1); guard let u = t.request.url, let r = HTTPURLResponse(url: u, statusCode: st, httpVersion: "HTTP/1.1", headerFields: head) else { return fail(t) }; say(t, id) { t.didReceive(r) }; try? h.seek(toOffset: UInt64(a))
        while a <= z, onMain({ self.live[id] != nil }), let d = try? h.read(upToCount: Int(min(524_288, z - a + 1))), !d.isEmpty { a += Int64(d.count); say(t, id) { t.didReceive(d) } }; say(t, id) { t.didFinish(); self.live[id] = nil }
    }
    /// Small pictures seen before stay, up to 400 MB, so the timeline is there without the box.
    func tidy() { q.async { let k: Set<URLResourceKey> = [.contentAccessDateKey, .fileSizeKey]; let l = ((try? FileManager.default.contentsOfDirectory(at: self.seen, includingPropertiesForKeys: Array(k))) ?? []).compactMap { u in (try? u.resourceValues(forKeys: k)).map { (u, $0.contentAccessDate ?? .distantPast, $0.fileSize ?? 0) } }; var n = l.reduce(0) { $0 + $1.2 }; for x in l.sorted(by: { $0.1 < $1.1 }) where n > 400_000_000 { try? FileManager.default.removeItem(at: x.0); n -= x.2 } } }
    func forget() { for f in (try? FileManager.default.contentsOfDirectory(at: seen, includingPropertiesForKeys: nil)) ?? [] { try? FileManager.default.removeItem(at: f) } }
}

/// A page of the box itself, signed in already. It has no way to the phone.
final class Page: UIViewController, WKNavigationDelegate {
    private let path: String
    private var base = "", web: WKWebView!
    init(_ p: String) { path = p.hasPrefix("/") && !p.hasPrefix("//") ? p : "/files/"; super.init(nibName: nil, bundle: nil); modalPresentationStyle = .fullScreen }
    required init?(coder: NSCoder) { nil }
    override func viewDidLoad() {
        super.viewDidLoad(); view.backgroundColor = .systemBackground; let c = WKWebViewConfiguration(); c.websiteDataStore = .nonPersistent(); web = WKWebView(frame: .zero, configuration: c); web.navigationDelegate = self; web.allowsBackForwardNavigationGestures = true; let b = UIButton(type: .system); b.setTitle("Done", for: .normal); b.titleLabel?.font = .boldSystemFont(ofSize: 17); b.addTarget(self, action: #selector(out), for: .touchUpInside); for v in [web!, b] as [UIView] { v.translatesAutoresizingMaskIntoConstraints = false; view.addSubview(v) }; let g = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([b.topAnchor.constraint(equalTo: g.topAnchor), b.trailingAnchor.constraint(equalTo: g.trailingAnchor, constant: -18), b.heightAnchor.constraint(equalToConstant: 44), web.topAnchor.constraint(equalTo: b.bottomAnchor), web.leadingAnchor.constraint(equalTo: view.leadingAnchor), web.trailingAnchor.constraint(equalTo: view.trailingAnchor), web.bottomAnchor.constraint(equalTo: view.bottomAnchor)])
        DispatchQueue.global().async { let at = try? Hub.one.net.base(); main { guard let at = at, let u = URL(string: at + self.path), let host = u.host else { self.out(); return }; self.base = at; let left = DispatchGroup(); for (k, v) in Hub.one.net.allCookies() { var p: [HTTPCookiePropertyKey: Any] = [.name: k, .value: v, .path: "/", .domain: host]; if at.hasPrefix("https") { p[.secure] = "TRUE" }; if let c = HTTPCookie(properties: p) { left.enter(); self.web.configuration.websiteDataStore.httpCookieStore.setCookie(c) { left.leave() } } }; left.notify(queue: .main) { self.web.load(URLRequest(url: u)) } } }
    }
    @objc private func out() { dismiss(animated: true) }
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) { guard let u = a.request.url else { return decisionHandler(.cancel) }; let s = u.absoluteString; if a.targetFrame?.isMainFrame == false || s == base || s.hasPrefix(base + "/") || u.scheme == "about" || u.scheme == "blob" { return decisionHandler(.allow) }; decisionHandler(.cancel); if ["https", "http", "mailto", "tel"].contains(u.scheme ?? "") { UIApplication.shared.open(u) } }
    /// Only the box's own certificate, byte for byte.
    func webView(_ w: WKWebView, didReceive c: URLAuthenticationChallenge, completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) { let pin = Hub.one.net.keep("pin"); guard c.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust, let t = c.protectionSpace.serverTrust, !pin.isEmpty, URL(string: base)?.host == c.protectionSpace.host, base != Hub.one.net.away, let l = (SecTrustCopyCertificateChain(t) as? [SecCertificate])?.first else { return completionHandler(.performDefaultHandling, nil) }; if sha256(SecCertificateCopyData(l) as Data) == pin { completionHandler(.useCredential, URLCredential(trust: t)) } else { completionHandler(.cancelAuthenticationChallenge, nil) } }
}
