import AppKit

let app = NSApplication.shared
// No Dock icon until there is a window; the menu bar icon alone needs none.
app.setActivationPolicy(.accessory)
app.mainMenu = AppDelegate.makeMainMenu()

// Pictures for the design check: drawn before the event loop, so they also
// come out in a session without a screen, where launching never finishes.
if let picture = KarakosLogic.cliRenderOptions(from: CommandLine.arguments) {
    exit(MainWindowController().renderState(picture.stateName, to: picture.outputPath) ? 0 : 1)
}

let delegate = AppDelegate()
app.delegate = delegate
app.run()
