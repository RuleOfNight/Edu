import UIKit
import WebKit

/// Call open(from:) on the main thread. The host supplies an authenticated JSON transport.
@MainActor
final class AssistantPopup: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
    typealias Object = [String: Any]
    typealias Transport = (Object, @escaping (Object?) -> Void) -> () -> Void
    private let origin: URL
    private let send: Transport
    private let title: String
    private let suggestions: [String]
    private let session = UUID().uuidString
    private var active: String?
    private var cancel: (() -> Void)?
    private var destroyed = false
    private var panel: UIViewController?
    private weak var view: WKWebView?
    private var page: URL { URL(string: "/widget/v1/index.html#native=1", relativeTo: origin)!.absoluteURL }

    init(origin: URL, title: String = "Trợ lý", suggestions: [String] = [], send: @escaping Transport) {
        precondition(origin.scheme == "https" && origin.host != nil && origin.user == nil && origin.password == nil)
        self.origin = origin
        self.title = title
        self.suggestions = suggestions
        self.send = send
        super.init()
    }

    func open(from host: UIViewController) {
        guard !destroyed, panel?.presentingViewController == nil else { return }
        if panel == nil {
            let config = WKWebViewConfiguration()
            config.websiteDataStore = .nonPersistent()
            config.userContentController.add(self, name: "assistant")
            let web = WKWebView(frame: .zero, configuration: config)
            web.navigationDelegate = self
            let container = UIViewController()
            container.modalPresentationStyle = .fullScreen
            container.view = web
            panel = container
            view = web
            web.load(URLRequest(url: page))
        }
        if let panel = panel { host.present(panel, animated: true) }
    }

    func close() { panel?.dismiss(animated: true) }

    func destroy() {
        destroyed = true
        active = nil
        cancel?()
        cancel = nil
        view?.configuration.userContentController.removeScriptMessageHandler(forName: "assistant")
        view?.stopLoading()
        close()
        panel = nil
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.targetFrame?.isMainFrame == true && action.request.url == page ? .allow : .cancel)
    }

    private func emit(_ type: String, _ id: String = "", _ payload: Object = [:]) {
        var value: Object = ["type": type, "channel": "assistant:1", "request_id": id, "payload": payload]
        if type == "init" { value["title"] = title; value["suggestions"] = suggestions }
        view?.callAsyncJavaScript("window.assistantReceive(value)", arguments: ["value": value],
                                  in: nil, in: .page, completionHandler: nil)
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let source = message.frameInfo.securityOrigin
        guard !destroyed, message.webView === view, message.frameInfo.isMainFrame,
              source.protocol == "https", source.host == origin.host,
              (source.port == 0 ? 443 : source.port) == (origin.port ?? 443),
              let data = message.body as? Object, data["channel"] as? String == "assistant:1",
              let type = data["type"] as? String else { return }
        if type == "ready" { emit("init"); return }
        if type == "close" { close(); return }
        guard let id = data["request_id"] as? String, (1...96).contains(id.count) else { return }
        if type == "cancel", active == id {
            active = nil
            cancel?()
            cancel = nil
            return
        }
        guard active == nil else { return }
        var body: Object = ["session_id": session]
        if type == "history" { body["history"] = true }
        else if type == "send", let text = data["message"] as? String, (1...4000).contains(text.count) {
            body["message"] = text
            body["stream"] = false
        } else { return }
        active = id
        cancel = send(body) { [weak self] response in
            DispatchQueue.main.async {
                guard let self = self, self.active == id, !self.destroyed else { return }
                self.active = nil
                self.cancel = nil
                guard let result = response else { self.emit("error", id); return }
                if result["denied"] as? Bool == true { self.emit("error", id, result); return }
                if type == "history" { self.emit("history", id, result); return }
                self.emit("start", id, ["context": result["context"] as? String ?? ""])
                self.emit("delta", id, ["text": result["answer"] as? String ?? ""])
                if let table = result["table"] as? Object { self.emit("table", id, table) }
                self.emit("done", id)
            }
        }
    }
}
