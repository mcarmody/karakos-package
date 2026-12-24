import AppKit

let app = NSApplication.shared
// No Dock icon until there is a window; the menu bar icon alone needs none.
app.setActivationPolicy(.accessory)
app.mainMenu = AppDelegate.makeMainMenu()
let delegate = AppDelegate()
app.delegate = delegate
app.run()
