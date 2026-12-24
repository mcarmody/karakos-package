import Foundation

public enum AppState: String, CaseIterable {
    case size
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
        case .size: return 0
        case .progress, .failed: return 2
        case .browser: return 3
        case .done, .uninstall: return 6
        case .unsupported, .removing, .gone: return 0
        }
    }

    public var isBusyRay: Bool {
        switch self {
        case .progress, .browser: return true
        default: return false
        }
    }

    public var windowHeight: Double {
        switch self {
        case .size: return 440
        default: return 344
        }
    }
}

public enum MenuBarState: String, CaseIterable {
    case running
    case stopped
    case starting
    case setup
    case trouble

    public var showsRays: Bool {
        self == .running
    }

    public var isDimmed: Bool {
        self == .stopped
    }

    public var showsBadge: Bool {
        self == .trouble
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

    enum CodingKeys: String, CodingKey {
        case state
        case setupDone = "setup_done"
        case dashboardURL = "dashboard_url"
        case version
        case defaults
        case host
    }

    public init(
        state: String,
        setupDone: Bool,
        dashboardURL: String,
        version: String,
        defaults: VMResources,
        host: VMHost
    ) {
        self.state = state
        self.setupDone = setupDone
        self.dashboardURL = dashboardURL
        self.version = version
        self.defaults = defaults
        self.host = host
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
    public static let sizeWindowHeight: Double = 440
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
    public static let sliderWidth: Double = 130
    public static let valueWidth: Double = 36
    public static let buttonHeight: Double = 28
    public static let buttonMinWidth: Double = 84
    public static let buttonGap: Double = 10
    public static let rowMinHeight: Double = 40
    public static let confirmFieldWidth: Double = 220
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
    // Danger red for badge
    public static let badgeRed = (r: 0xD9 / 255.0, g: 0x3F / 255.0, b: 0x34 / 255.0)
}

public enum Copy {
    public static let appTitle = "Karakos"

    public static func heading(for state: AppState) -> String {
        switch state {
        case .size: return "Install Karakos on this Mac"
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

    public static func body(for state: AppState, macOSVersion: String = "12.7") -> String {
        switch state {
        case .size:
            return "Karakos runs in a private Linux machine of its own, apart from your files. Choose how much of this Mac it may use."
        case .progress:
            return "Keep this Mac awake and online. When this part is done, your browser opens for the questions."
        case .browser:
            return "Setup is open in your browser. Give Karakos a name, sign in to Claude and connect Discord there. This window waits for you."
        case .done:
            return "It starts by itself when you log in. Find it in the menu bar at the top of the screen."
        case .failed:
            return "The Ubuntu download did not finish. Check the internet connection, then try again. Finished steps are kept."
        case .unsupported:
            return "Karakos needs macOS 13 or later. This Mac has macOS \(macOSVersion). Update macOS in System Settings, then open Karakos again."
        case .uninstall:
            return "This deletes the Karakos machine with its settings, its memory and its conversations. It cannot be undone. Your Discord messages and your other files stay."
        case .removing:
            return "This takes a minute. Keep this window open."
        case .gone:
            return "You can now move the Karakos app to the Trash. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it."
        }
    }

    public static let cancelHeading = "Stop installing?"
    public static let cancelBody = "What is already downloaded stays, so the next try starts from here."
    public static let cancelStop = "Stop"
    public static let cancelKeep = "Keep installing"

    public static let installButton = "Install"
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
    public static let removingWait = "Deleting the Karakos machine"
    public static let confirmLabel = "Type karakos to confirm"

    public static let memoryLabel = "Memory"
    public static func memoryHelp(hostMemory: Int) -> String {
        "This Mac has \(hostMemory) GB. More memory lets more agents work at once."
    }
    public static let diskLabel = "Disk"
    public static func diskHelp(hostDiskFree: Int) -> String {
        "\(hostDiskFree) GB is free. It takes this space only as it fills."
    }
    public static let cpusLabel = "Processors"
    public static func cpusHelp(hostCPUs: Int) -> String {
        "This Mac has \(hostCPUs)."
    }
    public static let lanLabel = "Reach Karakos from other devices at home"
    public static let lanHelp = "Other devices on your network can open the dashboard. They still need its password."

    public static func menuStatusLine(for state: MenuBarState) -> String {
        switch state {
        case .running: return "Karakos is running"
        case .stopped: return "Karakos is stopped"
        case .starting: return "Karakos is starting…"
        case .setup: return "Setup is not finished"
        case .trouble: return "Karakos is not answering"
        }
    }

    public static func menuPrimaryAction(for state: MenuBarState) -> String? {
        switch state {
        case .running: return "Open dashboard"
        case .stopped: return nil
        case .starting: return nil
        case .setup: return "Open setup"
        case .trouble: return "Try again"
        }
    }

    public static let menuStart = "Start"
    public static let menuStop = "Stop"
    public static let menuUninstall = "Uninstall…"
    public static let menuQuitIcon = "Quit menu bar icon"

    public static let exampleProgressSteps: [StepLine] = [
        StepLine(step: "files", text: "Karakos files downloaded and checked", status: .done),
        StepLine(step: "vm", text: "Private Linux machine made", status: .done),
        StepLine(step: "bootstrap", text: "Installing the parts Karakos needs", status: .running),
    ]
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
