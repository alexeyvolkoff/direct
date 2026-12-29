import UIKit
import Capacitor

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }

        // UISceneStoryboardFile ("Main") automatically creates `window` with OmdBridgeViewController.
        // Defensively bind if UIKit did not populate `window`.
        if self.window == nil {
            let win = UIWindow(windowScene: windowScene)
            let storyboard = UIStoryboard(name: "Main", bundle: nil)
            win.rootViewController = storyboard.instantiateInitialViewController() ?? OmdBridgeViewController()
            win.makeKeyAndVisible()
            self.window = win
        }

        // Cold-start custom URL schemes (direct://, diskdirect://, onmydisk://)
        if let urlContext = connectionOptions.urlContexts.first {
            forwardDeepLink(urlContext.url)
            _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, open: urlContext.url, options: [:])
        }

        // Cold-start Universal Links
        for userActivity in connectionOptions.userActivities {
            if userActivity.activityType == NSUserActivityTypeBrowsingWeb, let url = userActivity.webpageURL {
                forwardDeepLink(url)
            }
            _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, continue: userActivity, restorationHandler: { _ in })
        }
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        guard let url = URLContexts.first?.url else { return }
        forwardDeepLink(url)
        _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, open: url, options: [:])
    }

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
        if userActivity.activityType == NSUserActivityTypeBrowsingWeb, let url = userActivity.webpageURL {
            forwardDeepLink(url)
        }
        _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, continue: userActivity, restorationHandler: { _ in })
    }

    func sceneDidDisconnect(_ scene: UIScene) {}
    func sceneDidBecomeActive(_ scene: UIScene) {}
    func sceneWillResignActive(_ scene: UIScene) {}
    func sceneWillEnterForeground(_ scene: UIScene) {}
    func sceneDidEnterBackground(_ scene: UIScene) {}

    private func forwardDeepLink(_ url: URL) {
        let raw = url.absoluteString
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "'", with: "\\'")
        let js = "window.__pendingDeepLinkUrl='\(raw)';window.dispatchEvent(new CustomEvent('omd-deeplink',{detail:{url:'\(raw)'}}));"
        DispatchQueue.main.async { [weak self] in
            if let vc = self?.window?.rootViewController as? CAPBridgeViewController {
                vc.webView?.evaluateJavaScript(js, completionHandler: nil)
            }
        }
    }
}
