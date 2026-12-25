import UIKit
import Capacitor

class OmdBridgeViewController: CAPBridgeViewController {
    override open func capacitorDidLoad() {
        super.capacitorDidLoad()
        bridge?.registerPluginInstance(NativeStoragePlugin())
        bridge?.registerPluginInstance(SocialSharePlugin())
    }
}
