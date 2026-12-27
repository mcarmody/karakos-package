import Foundation

/// Where Karakos lives on this Mac.
public enum InstallKind: String, CaseIterable {
    /// A virtual machine (bin/vm/karakos-vm.sh).
    case vm
    /// Directly on the Mac, as this account (bin/mac/karakos-local.sh).
    case local
}

/// A folder that macOS guards and asks about, with Local Install.
public struct GuardedFolder: Equatable {
    public let name: String
    public let checked: Bool

    public static let all = [
        GuardedFolder(name: "Desktop", checked: true),
        GuardedFolder(name: "Documents", checked: true),
        GuardedFolder(name: "Downloads", checked: false),
    ]
}

/// What an agent in the virtual machine may do with a shared folder.
public enum FolderLevel: String, Codable, CaseIterable {
    case look
    case change

    public var title: String {
        self == .look ? "Look only" : "Look and change"
    }
}

/// One line of `folders list --json`. `state` is ok, missing or pending.
public struct SharedFolder: Codable, Equatable {
    public let id: String
    public let level: FolderLevel
    public let name: String
    public let path: String
    public let mount: String
    public let since: String
    public let state: String
}

/// One row of the folder list in a window. `id` is nil while the folder is only
/// chosen and not yet in the list of the Mac.
public struct FolderRow: Equatable {
    public let id: String?
    public let name: String
    public let path: String
    public var level: FolderLevel
    public let missing: Bool

    public init(id: String? = nil, name: String, path: String, level: FolderLevel = .look, missing: Bool = false) {
        self.id = id
        self.name = name
        self.path = path
        self.level = level
        self.missing = missing
    }

    public init(_ folder: SharedFolder) {
        self.init(id: folder.id, name: folder.name, path: folder.path,
                  level: folder.level, missing: folder.state == "missing")
    }
}

/// A change to the shared folders of a machine that is there.
public enum FolderChange: Equatable {
    case add([String])
    case raise(String)
    case lower(String)
    case remove(String)

    /// More access waits for the current work; less access does not.
    public var waitsForWork: Bool {
        switch self {
        case .add, .raise: return true
        case .lower, .remove: return false
        }
    }
}

public enum AppState: String, CaseIterable {
    case welcome
    case whereToLive = "where"
    case size
    case folders
    case manage
    case restarting
    case request
    case phone
    case qr
    case devices
    case foldersLocal = "folders-local"
    case progress
    case browser
    case done
    case failed
    case unsupported
    case uninstall
    case removing
    case gone

    public var litRays: Int {
        switch self {
        case .welcome, .whereToLive, .size, .folders, .foldersLocal: return 0
        case .progress, .failed: return 2
        case .browser: return 3
        case .restarting: return 5
        case .done, .uninstall, .manage, .request, .phone, .qr, .devices: return 6
        case .unsupported, .removing, .gone: return 0
        }
    }

    public var isBusyRay: Bool {
        switch self {
        case .progress, .browser, .restarting: return true
        default: return false
        }
    }

    public var windowHeight: Double {
        switch self {
        case .whereToLive: return Layout.whereWindowHeight
        case .welcome, .size, .folders, .manage, .request, .foldersLocal, .phone, .qr, .devices:
            return Layout.tallWindowHeight
        default: return Layout.standardWindowHeight
        }
    }
}

public enum MenuBarState: String, CaseIterable {
    case running
    case stopped
    case starting
    case setup
    case trouble
    case restarting
    /// Running, with a folder request that waits.
    case asks

    public var showsRays: Bool {
        self == .running || self == .asks
    }

    public var isDimmed: Bool {
        self == .stopped
    }

    public var showsBadge: Bool {
        self == .trouble
    }

    public var showsQuestion: Bool {
        self == .asks
    }
}

public enum ProgressStatus: String, Codable, Equatable {
    case running
    case done
    case failed
}

public struct ProgressEvent: Codable, Equatable {
    public let step: String
    public let status: ProgressStatus
    public let text: String
    public let percent: Int?

    public init(step: String, status: ProgressStatus, text: String, percent: Int? = nil) {
        self.step = step
        self.status = status
        self.text = text
        self.percent = percent
    }
}

public struct VMResources: Codable, Equatable {
    public let memory: Int
    public let disk: Int
    public let cpus: Int

    public init(memory: Int, disk: Int, cpus: Int) {
        self.memory = memory
        self.disk = disk
        self.cpus = cpus
    }
}

public struct VMHost: Codable, Equatable {
    public let memory: Int
    public let diskFree: Int
    public let cpus: Int

    enum CodingKeys: String, CodingKey {
        case memory
        case diskFree = "disk_free"
        case cpus
    }

    public init(memory: Int, diskFree: Int, cpus: Int) {
        self.memory = memory
        self.diskFree = diskFree
        self.cpus = cpus
    }
}

public struct VMStatus: Codable, Equatable {
    public let state: String
    public let setupDone: Bool
    public let dashboardURL: String
    public let version: String
    public let defaults: VMResources
    public let host: VMHost
    /// The number of shared folders; nil from a script that does not say.
    public let folders: Int?

    enum CodingKeys: String, CodingKey {
        case state
        case setupDone = "setup_done"
        case dashboardURL = "dashboard_url"
        case version
        case defaults
        case host
        case folders
    }

    public init(
        state: String,
        setupDone: Bool,
        dashboardURL: String,
        version: String,
        defaults: VMResources,
        host: VMHost,
        folders: Int? = nil
    ) {
        self.state = state
        self.setupDone = setupDone
        self.dashboardURL = dashboardURL
        self.version = version
        self.defaults = defaults
        self.host = host
        self.folders = folders
    }

    public static let example = VMStatus(
        state: "absent",
        setupDone: false,
        dashboardURL: "http://127.0.0.1:3000",
        version: "0.1.0",
        defaults: VMResources(memory: 4, disk: 30, cpus: 2),
        host: VMHost(memory: 16, diskFree: 212, cpus: 8)
    )
}

public struct StepLine: Equatable {
    public let step: String
    public var text: String
    public var status: ProgressStatus

    public init(step: String, text: String, status: ProgressStatus) {
        self.step = step
        self.text = text
        self.status = status
    }
}

public struct FormLimits: Equatable {
    public let memoryMin: Int
    public let memoryMax: Int
    public let memoryDefault: Int
    public let diskMin: Int
    public let diskMax: Int
    public let diskStep: Int
    public let diskDefault: Int
    public let cpusMin: Int
    public let cpusMax: Int
    public let cpusDefault: Int
    public let hostMemory: Int
    public let hostDiskFree: Int
    public let hostCPUs: Int

    public init(
        memoryMin: Int,
        memoryMax: Int,
        memoryDefault: Int,
        diskMin: Int,
        diskMax: Int,
        diskStep: Int,
        diskDefault: Int,
        cpusMin: Int,
        cpusMax: Int,
        cpusDefault: Int,
        hostMemory: Int,
        hostDiskFree: Int,
        hostCPUs: Int
    ) {
        self.memoryMin = memoryMin
        self.memoryMax = memoryMax
        self.memoryDefault = memoryDefault
        self.diskMin = diskMin
        self.diskMax = diskMax
        self.diskStep = diskStep
        self.diskDefault = diskDefault
        self.cpusMin = cpusMin
        self.cpusMax = cpusMax
        self.cpusDefault = cpusDefault
        self.hostMemory = hostMemory
        self.hostDiskFree = hostDiskFree
        self.hostCPUs = hostCPUs
    }
}

public enum LaunchAction: Equatable {
    case showWindow(AppState, needsStart: Bool)
    case openDashboardAndMenuBar(needsStart: Bool)
}

public struct RenderRequest: Equatable {
    public let stateName: String
    public let outputPath: String

    public init(stateName: String, outputPath: String) {
        self.stateName = stateName
        self.outputPath = outputPath
    }
}

public enum Layout {
    public static let windowWidth: Double = 520
    public static let tallWindowHeight: Double = 440
    public static let whereWindowHeight: Double = 500
    public static let standardWindowHeight: Double = 344
    public static let detailsExtraHeight: Double = 160
    public static let bandHeight: Double = 96
    public static let markWidth: Double = 74
    public static let markLeft: Double = 28
    public static let markCenterY: Double = 60
    public static let brandGap: Double = 16
    public static let contentTop: Double = 18
    public static let contentRight: Double = 24
    public static let contentBottom: Double = 20
    public static let contentLeft: Double = 28
    public static let headingSize: Double = 17
    public static let bodySize: Double = 13
    public static let helpSize: Double = 11
    public static let buttonHeight: Double = 28
    public static let buttonMinWidth: Double = 84
    public static let buttonGap: Double = 10
    public static let rowMinHeight: Double = 40
    public static let folderTableHeight: Double = 148
    public static let folderRowHeight: Double = 42
    public static let folderToolsHeight: Double = 26
    public static let folderPopUpWidth: Double = 150
    public static let alertWidth: Double = 300
    public static let confirmFieldWidth: Double = 220
    public static let welcomeColumnWidth: Double = 118
    public static let qrSide: Double = 148
    public static let deviceRowHeight: Double = 42
    public static let cardTextLeft: Double = 38
    public static let menuBarIconHeight: Double = 18
    public static let menuBarBadgeSize: Double = 11
}

public enum BrandColors {
    // Ground #1D1612
    public static let bandGround = (r: 0x1D / 255.0, g: 0x16 / 255.0, b: 0x12 / 255.0)
    // Glow #E0A35C
    public static let glow = (r: 0xE0 / 255.0, g: 0xA3 / 255.0, b: 0x5C / 255.0)
    // Text #F2E3D1
    public static let bandText = (r: 0xF2 / 255.0, g: 0xE3 / 255.0, b: 0xD1 / 255.0)
    // Mark #E0A35C
    public static let markFill = (r: 0xE0 / 255.0, g: 0xA3 / 255.0, b: 0x5C / 255.0)
    // Ray off #6D5235
    public static let rayOff = (r: 0x6D / 255.0, g: 0x52 / 255.0, b: 0x35 / 255.0)
    // Ray on #FFC67F
    public static let rayOn = (r: 0xFF / 255.0, g: 0xC6 / 255.0, b: 0x7F / 255.0)
    // Reduced motion busy ray #B98A52
    public static let rayBusyStatic = (r: 0xB9 / 255.0, g: 0x8A / 255.0, b: 0x52 / 255.0)
    // The "?" on the icon
    public static let askText = (r: 0x2A / 255.0, g: 0x1C / 255.0, b: 0x10 / 255.0)
    // Danger red for badge
    public static let badgeRed = (r: 0xD9 / 255.0, g: 0x3F / 255.0, b: 0x34 / 255.0)
}

public enum Copy {
    public static let appTitle = "Karakos"

    public static func heading(for state: AppState, kind: InstallKind = .vm) -> String {
        switch state {
        case .welcome: return "Karakos is a household assistant of your own"
        case .whereToLive: return "Where should Karakos live?"
        case .size: return "How much of this Mac may it use?"
        case .folders: return "Share folders with Karakos"
        case .manage: return "Shared folders"
        case .restarting: return "Restarting the virtual machine"
        case .request: return asksHeading(assistant)
        case .phone, .devices: return approveHeading
        case .qr: return addDeviceHeading
        case .foldersLocal: return "Your files, with Local Install"
        case .progress: return "Installing Karakos"
        case .browser: return "Go on in your browser"
        case .done: return "Karakos is running"
        case .failed: return "The installation stopped"
        case .unsupported: return "This Mac cannot run Karakos"
        case .uninstall: return "Uninstall Karakos?"
        case .removing: return "Uninstalling Karakos"
        case .gone: return "Karakos is uninstalled"
        }
    }

    public static func body(
        for state: AppState,
        kind: InstallKind = .vm,
        macOSVersion: String = "12.7",
        accountName: String = ""
    ) -> String {
        switch state {
        case .welcome:
            return "It is a small team of AI agents that lives on this Mac and thinks with Claude."
        case .whereToLive:
            return "Both run in your own account, \(accountName)."
        case .size:
            return "The standard sizes suit most homes. You can leave them."
        case .folders:
            return "It can open only the folders in this list. You can change the list later, and Karakos can ask you for a folder when it needs one."
        case .manage:
            return "Karakos can open only the folders in this list."
        case .restarting:
            return restartingBody(assistant)
        case .request:
            return cannotSeeNames(assistant)
        case .phone:
            return "A passkey proves it is you. For that, this Mac needs a web address with HTTPS."
        case .qr:
            return "The code works once, for 10 minutes. It shows only here, so the virtual machine cannot use it."
        case .devices:
            return "These devices may answer for you, at this address."
        case .foldersLocal:
            return "Karakos runs as you, so there is no list of folders to keep. macOS guards these three itself and asks you once for each. Let it ask now, while you are here."
        case .progress:
            return "Keep this Mac awake and online. When this part is done, your browser opens for the questions."
        case .browser:
            return "Setup is open there. Tell Karakos about yourself, sign in to Claude and connect Discord. This window waits for you."
        case .done:
            return "It starts by itself when you log in. Find it in the menu bar at the top of the screen."
        case .failed:
            return "A step did not finish. Check the internet connection, then try again. Finished steps are kept."
        case .unsupported:
            return "Karakos needs macOS 13 or later. This Mac has macOS \(macOSVersion). Update macOS in System Settings, then open Karakos again."
        case .uninstall:
            switch kind {
            case .vm:
                return "This deletes the virtual machine with its settings, memory and conversations. It cannot be undone. Your shared folders, your other files and your Discord messages stay."
            case .local:
                return "This deletes Karakos with its settings, memory and conversations. It cannot be undone. Your other files, also those that Karakos changed, and your Discord messages stay."
            }
        case .removing:
            return "This takes a minute. Keep this window open."
        case .gone:
            return "You can now move the Karakos app to the Trash. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it."
        }
    }

    public static func accountName(full: String, short: String) -> String {
        full.trimmingCharacters(in: .whitespaces).isEmpty ? short : full
    }

    public static let welcomeRows: [(title: String, text: String)] = [
        ("What it does", "Answers questions, keeps plans and lists, and works on longer jobs. It reads your mail and calendar if you connect them, and remembers what you tell it."),
        ("Where you talk", "In Discord, or in the dashboard in your browser."),
        ("What it needs", "A paid Claude plan and a free Discord account. It works while this Mac is on and awake."),
    ]

    public static func cardTitle(for kind: InstallKind) -> String {
        kind == .vm ? "Virtual Machine" : "Local Install"
    }
    public static let recommended = "Recommended"
    public static func cardText(for kind: InstallKind) -> String {
        switch kind {
        case .vm: return "A separate computer inside this Mac. Karakos opens only the folders you share with it."
        case .local: return "Directly on this Mac, as you. Karakos can open, change and delete any file that you can."
        }
    }
    public static func sizeLine(memory: Int, disk: Int) -> String {
        "Uses \(memory) GB of memory and up to \(disk) GB of disk."
    }
    public static let changeLink = "Change…"
    public static let somewhereElseLink = "Install it somewhere else…"
    public static let foldersEverythingElse = "Everything else in your home folder is open to Karakos without a question."
    public static let foldersProgramName = "In its question, macOS calls the program python3.12."

    public static let cancelHeading = "Stop installing?"
    public static let cancelBody = "What is already downloaded stays, so the next try starts from here."
    public static let cancelStop = "Stop"
    public static let cancelKeep = "Keep installing"

    public static let installButton = "Install"
    public static let continueButton = "Continue"
    public static let backButton = "Back"
    public static let doneButton = "Done"
    public static let standardSizesButton = "Use standard sizes"
    public static let showDetailsButton = "Show details"
    public static let hideDetailsButton = "Hide details"
    public static let cancelButton = "Cancel"
    public static let openSetupAgainButton = "Open setup again"
    public static let closeButton = "Close"
    public static let openDashboardButton = "Open dashboard"
    public static let copyDetailsButton = "Copy details"
    public static let tryAgainButton = "Try again"
    public static let quitButton = "Quit"
    public static let openSystemSettingsButton = "Open System Settings"
    public static let uninstallButton = "Uninstall"

    public static let browserWait = "Waiting for setup to finish"
    public static func removingWait(for kind: InstallKind) -> String {
        kind == .vm ? "Deleting the virtual machine" : "Deleting Karakos"
    }
    public static let confirmLabel = "Type karakos to confirm"

    public static let memoryLabel = "Memory"
    public static func memoryHelp(hostMemory: Int) -> String {
        "This Mac has \(hostMemory) GB. More lets more agents work at once."
    }
    public static let diskLabel = "Disk"
    public static func diskHelp(hostDiskFree: Int) -> String {
        "\(hostDiskFree) GB is free. It takes this space only as it fills."
    }
    public static let cpusLabel = "Processors"
    public static func cpusHelp(hostCPUs: Int) -> String {
        "This Mac has \(hostCPUs)."
    }
    public static let lanLabel = "Open the dashboard from other devices at home"
    public static let lanHelp = "They still need its password."

    public static func menuStatusLine(for state: MenuBarState) -> String {
        switch state {
        case .running: return "Karakos is running"
        case .stopped: return "Karakos is stopped"
        case .starting: return "Karakos is starting…"
        case .setup: return "Setup is not finished"
        case .trouble: return "Karakos is not answering"
        case .restarting: return "Restarting the virtual machine…"
        case .asks: return asksHeading(assistant)
        }
    }

    public static func menuPrimaryAction(for state: MenuBarState) -> String? {
        switch state {
        case .running: return "Open dashboard"
        case .stopped: return nil
        case .starting: return nil
        case .setup: return "Open setup"
        case .trouble: return "Try again"
        case .restarting: return nil
        case .asks: return answerButton
        }
    }

    public static let menuSharedFolders = "Shared folders…"
    public static let folderFailed = "The folder could not be added. Karakos runs without it."

    // MARK: Approval from another device

    public static let menuAnswerElsewhere = "Answer from another device…"
    public static let approveHeading = "Answer from another device"
    public static let phoneRowTitle = "Answer from your phone"
    public static let phoneRowText = "Approve a folder with a passkey when you are not at this Mac."
    public static let setUpButton = "Set up…"
    public static let addressLabel = "Address"
    public static let addressPlaceholder = "https://approve.example"
    public static let checkButton = "Check"
    public static let checkingAddress = "Checking the address…"
    public static let noAddressYet = "No address yet? The guide shows how to make one. Until then, answer in this app, also over screen sharing."
    public static func listenLine(_ port: Int) -> String {
        "The address must pass requests to http://127.0.0.1:\(port) on this Mac."
    }
    public static let openGuideLink = "Open the guide"
    public static let changeAddressHeading = "Change the address?"
    public static func changeAddressBody(_ count: Int) -> String {
        "A passkey works only for its own address. Changing it removes \(count) \(count == 1 ? "device" : "devices")."
    }
    public static let changeAndRemoveButton = "Change and remove"
    public static let addDeviceHeading = "Add a device"
    public static let addDeviceSteps = [
        "Point the camera of your phone at the code.",
        "Open the page, then save the passkey.",
        "On a computer, copy the link instead.",
    ]
    public static let qrLabel = "Code that adds a device"
    public static let copyLinkButton = "Copy the link"
    public static let linkCopiedButton = "Link copied"
    public static let codeEnded = "This code has ended."
    public static let newCodeButton = "New code"
    public static let removeButton = "Remove"
    public static func removeDeviceLabel(_ name: String) -> String {
        "Remove \(name)"
    }
    public static let addDeviceButton = "Add a device"
    public static let noDevices = "No devices yet."
    public static let devicesFull = "10 devices at most. Remove one to add another."
    public static let noPort = "Nothing from another device works now: every port that Karakos may use on this Mac is taken."
    public static let devicesDamagedHeading = "Karakos cannot read its list of devices"
    public static func devicesDamagedText(_ path: String) -> String {
        "Answering from another device is off. The file is \(path). Move it away to set this up again."
    }
    public static let deviceNotSaved = "Karakos could not save the change. Try again."

    // MARK: Shared folders

    /// The name of the assistant comes later.
    public static let assistant = "Karakos"
    public static let noFoldersTitle = "No folders shared"
    public static let noFoldersText = "That is fine to start with. Karakos keeps its own files in the virtual machine."
    public static let changeIncludesDeleting = "“Look and change” includes deleting."
    public static let folderNotFound = "Not found"
    public static let addFolderLabel = "Add a folder"
    public static let removeFolderLabel = "Stop sharing the selected folder"
    public static func folderAccessLabel(_ name: String) -> String {
        "Access to \(name)"
    }

    /// The sentence of the script for a place that no list may hold.
    public static let protectedSentence = "This folder cannot be shared. It holds macOS's or Karakos's own files. Choose a folder inside it instead."
    public static let blockedHeading = "This folder cannot be shared"
    public static let blockedBody = "It holds macOS's or Karakos's own files. With them, an agent could change its own limits. Choose a folder inside it instead."
    public static let chooseAnotherButton = "Choose another"

    public static func removeHeading(_ name: String) -> String {
        "Stop sharing \(name)?"
    }
    public static let removeBody = "\(assistant) loses it now: the virtual machine restarts and its current work stops. Your files stay where they are. What \(assistant) already copied or remembers stays with \(assistant)."
    public static let keepButton = "Keep"
    public static let stopSharingButton = "Stop sharing"

    public static let restartHeading = "Restart the virtual machine?"
    public static let restartBody = "To change the folders, the virtual machine restarts. It waits until \(assistant) has finished its current work."
    public static let lowerBody = "\(assistant) may still look, but no longer change."
    public static let restartButton = "Restart"
    public static let restartNowButton = "Restart now"

    public static let finishedWorkStep = "\(assistant) finished what it was doing"
    public static let restartStep = "Restarting the virtual machine"
    public static let waitingStep = "Waiting until the current work is finished."

    private static func added(_ names: [String]) -> String {
        names.count == 1 ? names[0] : "\(names.count) folders"
    }
    public static func restartingHeading(for change: FolderChange) -> String {
        if case .add(let names) = change { return "Adding \(added(names))" }
        return heading(for: .restarting)
    }
    public static func menuRestartingLine(for change: FolderChange) -> String {
        if case .add(let names) = change { return "Restarting to add \(added(names))…" }
        return menuStatusLine(for: .restarting)
    }

    // MARK: Folder requests. The agent's name comes from the request.

    public static let answerButton = "Answer…"
    public static func asksHeading(_ agent: String) -> String {
        "\(agent) asks for a folder"
    }
    public static func agentSays(_ agent: String) -> String {
        "\(agent) says"
    }
    public static func agentMay(_ agent: String) -> String {
        "\(agent) may"
    }
    public static let folderLabel = "Folder"
    public static func askedForName(_ name: String) -> String {
        "\"\(name)\" is what it asked for"
    }
    public static func unknownName(_ agent: String) -> String {
        "\(agent) does not know its name"
    }
    public static let chooseButton = "Choose…"
    public static func panelMessage(_ agent: String, folder: String?) -> String {
        folder.map { "\(agent) asks for \"\($0)\"" } ?? "Choose the folder for \(agent)"
    }
    public static func cannotSeeNames(_ agent: String) -> String {
        "\(agent) cannot see the names of your folders, so it asks you to pick."
    }
    public static func restartsNote(_ agent: String) -> String {
        "To add a folder, the virtual machine restarts. Karakos waits until \(agent) has finished its current work."
    }
    public static let sharedAlreadyNote = "This folder is shared already. Nothing restarts."
    public static let refuseButton = "Refuse"
    public static let allowButton = "Allow"
    public static let allowRestartButton = "Allow and restart"
    public static let requestEnded = "This request has ended. Nothing was changed."
    public static func restartingBody(_ agent: String) -> String {
        "\(agent) does not answer during the restart. Messages you send meanwhile wait for it."
    }
    public static func finishedStep(_ agent: String) -> String {
        "\(agent) finished what it was doing"
    }

    public static let menuStart = "Start"
    public static let menuStop = "Stop"
    public static let menuUninstall = "Uninstall…"
    public static let menuQuitIcon = "Quit menu bar icon"

    public static func exampleProgressSteps(for kind: InstallKind) -> [StepLine] {
        [
            StepLine(step: "files", text: "Karakos files downloaded and checked", status: .done),
            kind == .vm
                ? StepLine(step: "vm", text: "Virtual machine made", status: .done)
                : StepLine(step: "folder-questions", text: "macOS has asked about your folders", status: .done),
            StepLine(step: "bootstrap", text: "Installing the parts Karakos needs", status: .running),
        ]
    }
    public static let noStatus = "Karakos could not look at this Mac. Try again."
    public static let setupPageMissing = "The setup page does not answer. Try again: the installation goes on where it stopped."
    public static let uninstallFailed = "Karakos could not be removed completely. Try again."
    public static let startFailed = "Karakos did not start. Try again."

    public static let exampleFailureNote = "download: connection closed after 212 MB of 598 MB"
}

public enum MarkGeometry {
    // View box 40 50 1746 1134, matching mark() in wizard/js/dom.js.
    public static let viewBoxX: Double = 40
    public static let viewBoxY: Double = 50
    public static let viewBoxWidth: Double = 1746
    public static let viewBoxHeight: Double = 1134
    public static let flipWidth: Double = 1826

    public static let bracePath = "M278 72H705A154 154 0 0 1 859 226V238H760A60 60 0 0 0 705 178H460L552 332H859V435H495Z"
    public static let centerTriangleOuter: [(Double, Double)] = [(546, 515), (1280, 515), (913, 1116)]
    public static let centerTriangleInner: [(Double, Double)] = [(728, 616), (913, 922), (1098, 616)]

    // Left-side rays (indices 0, 1, 2). Right-side rays are mirrored (indices 5, 4, 3).
    public static let halfRays: [[(Double, Double)]] = [
        [(135, 610), (457, 530), (510, 615), (162, 710)],
        [(60, 967), (552, 685), (604, 770), (112, 1055)],
        [(397, 1092), (644, 838), (698, 922), (467, 1162)],
    ]
}
