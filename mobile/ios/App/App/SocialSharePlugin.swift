import Foundation
import UIKit
import Photos
import Capacitor

@objc(SocialSharePlugin)
public class SocialSharePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SocialSharePlugin"
    public let jsName = "SocialShare"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "shareImage", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "saveImage", returnType: CAPPluginReturnPromise)
    ]

    private func decodeDataUrl(_ dataUrl: String) -> (data: Data, ext: String)? {
        let trimmed = dataUrl.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        var ext = "png"
        var payload = trimmed
        if trimmed.hasPrefix("data:"), let commaIdx = trimmed.firstIndex(of: ",") {
            let header = String(trimmed[trimmed.index(trimmed.startIndex, offsetBy: 5)..<commaIdx]).lowercased()
            if header.contains("jpeg") || header.contains("jpg") {
                ext = "jpg"
            } else if header.contains("webp") {
                ext = "webp"
            }
            payload = String(trimmed[trimmed.index(after: commaIdx)...])
        }
        guard let data = Data(base64Encoded: payload, options: [.ignoreUnknownCharacters]), !data.isEmpty else {
            return nil
        }
        return (data, ext)
    }

    private func sanitizeFilename(_ raw: String?, defaultExt: String) -> String {
        let trimmed = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let fallback = "direct-booth-\(Int(Date().timeIntervalSince1970)).\(defaultExt)"
        if trimmed.isEmpty { return fallback }
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._-"))
        let cleaned = trimmed.unicodeScalars.map { allowed.contains($0) ? Character($0) : "_" }
        var out = String(cleaned)
        if !out.contains(".") {
            out += ".\(defaultExt)"
        }
        return out
    }

    @objc func shareImage(_ call: CAPPluginCall) {
        guard let dataUrl = call.getString("dataUrl"), !dataUrl.isEmpty,
              let decoded = decodeDataUrl(dataUrl) else {
            call.reject("Invalid or missing dataUrl")
            return
        }

        let filename = sanitizeFilename(call.getString("filename"), defaultExt: decoded.ext)
        let text = call.getString("text") ?? ""
        let platform = (call.getString("platform") ?? "").lowercased()

        let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("social_share", isDirectory: true)
        try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        let fileUrl = tempDir.appendingPathComponent(filename)

        var items: [Any] = []
        if let image = UIImage(data: decoded.data) {
            items.append(image)
        } else {
            do {
                try decoded.data.write(to: fileUrl, options: .atomic)
                items.append(fileUrl)
            } catch {
                call.reject("Failed to write temporary share file: \(error.localizedDescription)")
                return
            }
        }
        if !text.isEmpty {
            items.append(text)
        }

        DispatchQueue.main.async {
            var copiedCaption = false
            if !text.isEmpty && (platform == "instagram" || platform == "facebook") {
                UIPasteboard.general.string = text
                copiedCaption = true
            }

            guard let presenter = self.bridge?.viewController else {
                call.reject("Unable to present share sheet")
                return
            }

            let activityVC = UIActivityViewController(activityItems: items, applicationActivities: nil)
            if let popover = activityVC.popoverPresentationController {
                popover.sourceView = presenter.view
                popover.sourceRect = CGRect(
                    x: presenter.view.bounds.midX,
                    y: presenter.view.bounds.midY,
                    width: 0,
                    height: 0
                )
                popover.permittedArrowDirections = []
            }

            activityVC.completionWithItemsHandler = { activityType, completed, _, error in
                if let error = error {
                    call.reject("Share failed: \(error.localizedDescription)")
                    return
                }
                call.resolve([
                    "shared": completed,
                    "aborted": !completed,
                    "target": activityType?.rawValue ?? "chooser",
                    "captionCopied": copiedCaption
                ])
            }

            presenter.present(activityVC, animated: true, completion: nil)
        }
    }

    @objc func saveImage(_ call: CAPPluginCall) {
        guard let dataUrl = call.getString("dataUrl"), !dataUrl.isEmpty,
              let decoded = decodeDataUrl(dataUrl),
              let image = UIImage(data: decoded.data) else {
            call.reject("Invalid or missing image data")
            return
        }

        let performSave = {
            PHPhotoLibrary.shared().performChanges({
                PHAssetChangeRequest.creationRequestForAsset(from: image)
            }, completionHandler: { success, error in
                if success {
                    call.resolve([
                        "saved": true,
                        "filename": self.sanitizeFilename(call.getString("filename"), defaultExt: decoded.ext)
                    ])
                } else {
                    call.reject("Save failed: \(error?.localizedDescription ?? "Unknown error")")
                }
            })
        }

        if #available(iOS 14, *) {
            PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
                if status == .authorized || status == .limited {
                    performSave()
                } else {
                    call.reject("Photo library permission denied")
                }
            }
        } else {
            PHPhotoLibrary.requestAuthorization { status in
                if status == .authorized {
                    performSave()
                } else {
                    call.reject("Photo library permission denied")
                }
            }
        }
    }
}
