import CryptoKit
import Foundation
#if canImport(CoreImage)
import CoreImage
#endif

var passed = 0
var failed = 0

func check(_ condition: Bool, _ name: String, file: StaticString = #file, line: UInt = #line) {
    if condition {
        passed += 1
    } else {
        failed += 1
        fputs("FAIL: \(name) (\(file):\(line))\n", stderr)
    }
}

func checkEqual<T: Equatable>(_ actual: T, _ expected: T, _ name: String, file: StaticString = #file, line: UInt = #line) {
    if actual == expected {
        passed += 1
    } else {
        failed += 1
        fputs("FAIL: \(name) — expected \(expected), got \(actual) (\(file):\(line))\n", stderr)
    }
}

// 1. parseProgressLine
do {
    let e1 = KarakosLogic.parseProgressLine(#"{"step":"vm","status":"running","text":"Creating machine","percent":30}"#)
    checkEqual(e1, ProgressEvent(step: "vm", status: .running, text: "Creating machine", percent: 30), "parse progress with percent")

    let e2 = KarakosLogic.parseProgressLine(#"{"step":"bootstrap","status":"running","text":"Installing parts","percent":null}"#)
    checkEqual(e2, ProgressEvent(step: "bootstrap", status: .running, text: "Installing parts", percent: nil), "parse progress with null percent")

    let e3 = KarakosLogic.parseProgressLine("not json at all")
    check(e3 == nil, "non-json returns nil")

    let e4 = KarakosLogic.parseProgressLine(#"{"step":"vm","status":"bogus","text":"bad","percent":1}"#)
    check(e4 == nil, "unknown status returns nil")

    let e5 = KarakosLogic.parseProgressLine(#"  {"step":"done","status":"done","text":"Finished","percent":100}  "#)
    checkEqual(e5?.status, .done, "parse progress trims whitespace")
}

// 2. parseStatusJSON
do {
    let raw = #"{"state":"running","setup_done":true,"dashboard_url":"http://127.0.0.1:3000","version":"1.2.3","defaults":{"memory":4,"disk":30,"cpus":2},"host":{"memory":16,"disk_free":212,"cpus":8}}"#
    let status = KarakosLogic.parseStatusJSON(raw)
    check(status != nil, "parse valid status json")
    checkEqual(status?.state, "running", "status state")
    checkEqual(status?.setupDone, true, "status setup_done")
    checkEqual(status?.dashboardURL, "http://127.0.0.1:3000", "status dashboard_url")
    checkEqual(status?.defaults.memory, 4, "status defaults memory")
    checkEqual(status?.host.diskFree, 212, "status host disk_free")
    check(KarakosLogic.parseStatusJSON("{bad") == nil, "bad status json returns nil")
}

// 3. launchAction (script-to-state table)
do {
    let absent = VMStatus.example
    checkEqual(KarakosLogic.launchAction(from: absent), .showWindow(.welcome, needsStart: false), "absent -> welcome")

    let runningNoSetup = VMStatus(
        state: "running", setupDone: false, dashboardURL: "", version: "",
        defaults: VMResources(memory: 4, disk: 30, cpus: 2),
        host: VMHost(memory: 16, diskFree: 212, cpus: 8)
    )
    checkEqual(KarakosLogic.launchAction(from: runningNoSetup), .showWindow(.browser, needsStart: false), "running setup=false -> browser")

    let stoppedNoSetup = VMStatus(
        state: "stopped", setupDone: false, dashboardURL: "", version: "",
        defaults: VMResources(memory: 4, disk: 30, cpus: 2),
        host: VMHost(memory: 16, diskFree: 212, cpus: 8)
    )
    checkEqual(KarakosLogic.launchAction(from: stoppedNoSetup), .showWindow(.browser, needsStart: true), "stopped setup=false -> browser + start")

    let runningDone = VMStatus(
        state: "running", setupDone: true, dashboardURL: "http://127.0.0.1:3000", version: "1.0.0",
        defaults: VMResources(memory: 4, disk: 30, cpus: 2),
        host: VMHost(memory: 16, diskFree: 212, cpus: 8)
    )
    checkEqual(KarakosLogic.launchAction(from: runningDone), .openDashboardAndMenuBar(needsStart: false), "running setup=true -> dashboard")

    let stoppedDone = VMStatus(
        state: "stopped", setupDone: true, dashboardURL: "http://127.0.0.1:3000", version: "1.0.0",
        defaults: VMResources(memory: 4, disk: 30, cpus: 2),
        host: VMHost(memory: 16, diskFree: 212, cpus: 8)
    )
    checkEqual(KarakosLogic.launchAction(from: stoppedDone), .openDashboardAndMenuBar(needsStart: true), "stopped setup=true -> start + dashboard")
}

// 4. stateFromExitCode
do {
    checkEqual(KarakosLogic.stateFromExitCode(0, setupDone: false), .browser, "exit 0 setup=false -> browser")
    checkEqual(KarakosLogic.stateFromExitCode(0, setupDone: true), .done, "exit 0 setup=true -> done")
    checkEqual(KarakosLogic.stateFromExitCode(1, setupDone: false), .failed, "exit 1 -> failed")
    checkEqual(KarakosLogic.stateFromExitCode(5, setupDone: false), .failed, "exit 5 -> failed")
    checkEqual(KarakosLogic.stateFromExitCode(4, setupDone: false), .unsupported, "exit 4 -> unsupported")
    checkEqual(KarakosLogic.stateFromExitCode(99, setupDone: false), .failed, "unknown exit -> failed")
}

// 5. menuBarState
do {
    let base = VMStatus.example
    func s(_ state: String, _ setupDone: Bool) -> VMStatus {
        VMStatus(state: state, setupDone: setupDone, dashboardURL: base.dashboardURL,
                 version: base.version, defaults: base.defaults, host: base.host)
    }
    checkEqual(KarakosLogic.menuBarState(from: s("running", true), dashboardReachable: true), .running, "running reachable")
    checkEqual(KarakosLogic.menuBarState(from: s("running", true), dashboardReachable: false), .trouble, "running unreachable -> trouble")
    checkEqual(KarakosLogic.menuBarState(from: s("running", false), dashboardReachable: true), .setup, "running setup=false -> setup")
    checkEqual(KarakosLogic.menuBarState(from: s("stopped", true), dashboardReachable: false), .stopped, "stopped")
    checkEqual(KarakosLogic.menuBarState(from: s("starting", true), dashboardReachable: false), .starting, "starting")
}

// 6. applyProgressEvent & visibleSteps
do {
    var steps: [StepLine] = []
    KarakosLogic.applyProgressEvent(ProgressEvent(step: "a", status: .running, text: "Step A"), to: &steps)
    KarakosLogic.applyProgressEvent(ProgressEvent(step: "a", status: .done, text: "Step A done"), to: &steps)
    KarakosLogic.applyProgressEvent(ProgressEvent(step: "b", status: .done, text: "Step B"), to: &steps)
    KarakosLogic.applyProgressEvent(ProgressEvent(step: "c", status: .done, text: "Step C"), to: &steps)
    KarakosLogic.applyProgressEvent(ProgressEvent(step: "d", status: .running, text: "Step D"), to: &steps)
    checkEqual(steps.count, 4, "step updated in place")
    checkEqual(steps[0].status, .done, "step A marked done")
    checkEqual(steps[0].text, "Step A done", "step A text updated")
    let visible = KarakosLogic.visibleSteps(from: steps)
    checkEqual(visible.count, 3, "visible steps capped at 3")
    checkEqual(visible.map(\.step), ["b", "c", "d"], "visible steps are last 3")
}

// 7. uninstallWordMatches
do {
    check(KarakosLogic.uninstallWordMatches("karakos"), "exact match")
    check(KarakosLogic.uninstallWordMatches("  KARAKOS \n"), "case and whitespace ignored")
    check(!KarakosLogic.uninstallWordMatches("karako"), "partial rejected")
    check(!KarakosLogic.uninstallWordMatches(""), "empty rejected")
}

// 8. formLimits and clamping
do {
    let lim = KarakosLogic.formLimits(from: VMStatus.example)
    checkEqual(lim.memoryMin, 3, "memory min 3")
    checkEqual(lim.memoryMax, 12, "memory max 3/4 of 16")
    checkEqual(lim.memoryDefault, 4, "memory default 4")
    checkEqual(lim.diskMin, 20, "disk min 20")
    checkEqual(lim.diskMax, 200, "disk max rounded down to step 5 below 212-10")
    checkEqual(lim.diskStep, 5, "disk step 5")
    checkEqual(lim.diskDefault, 30, "disk default 30")
    checkEqual(lim.cpusMin, 1, "cpus min 1")
    checkEqual(lim.cpusMax, 8, "cpus max 8")
    checkEqual(lim.cpusDefault, 2, "cpus default 2")

    checkEqual(KarakosLogic.clampedMemory(1, limits: lim), 3, "clamp memory low")
    checkEqual(KarakosLogic.clampedMemory(99, limits: lim), 12, "clamp memory high")
    checkEqual(KarakosLogic.clampedDisk(10, limits: lim), 20, "clamp disk low")
    checkEqual(KarakosLogic.clampedDisk(33, limits: lim), 35, "snap disk to step 5")
    checkEqual(KarakosLogic.clampedCPUs(0, limits: lim), 1, "clamp cpus low")
    checkEqual(KarakosLogic.clampedCPUs(32, limits: lim), 8, "clamp cpus high")
}

// 9. buildCreateArguments
do {
    checkEqual(
        KarakosLogic.buildCreateArguments(memory: 4, disk: 30, cpus: 2, lan: false),
        ["create", "--memory", "4", "--disk", "30", "--cpus", "2", "--progress-json"],
        "create args without lan"
    )
    checkEqual(
        KarakosLogic.buildCreateArguments(memory: 6, disk: 50, cpus: 4, lan: true),
        ["create", "--memory", "6", "--disk", "50", "--cpus", "4", "--progress-json", "--lan"],
        "create args with lan"
    )
    checkEqual(
        KarakosLogic.buildUninstallArguments(),
        ["uninstall", "--yes", "--progress-json"],
        "uninstall args"
    )
}

// 10. macOS version support
do {
    check(!KarakosLogic.isSupportedMacOS(major: 12), "macOS 12 unsupported")
    check(KarakosLogic.isSupportedMacOS(major: 13), "macOS 13 supported")
    check(KarakosLogic.isSupportedMacOS(major: 15), "macOS 15 supported")
    checkEqual(KarakosLogic.macOSVersionString(major: 12, minor: 7, patch: 0), "12.7", "version string without patch")
    checkEqual(KarakosLogic.macOSVersionString(major: 14, minor: 2, patch: 1), "14.2.1", "version string with patch")
}

// 11. sanitizedDetailLine
do {
    checkEqual(
        KarakosLogic.sanitizedDetailLine(from: ["first", "download: connection closed", "  "]),
        "download: connection closed",
        "picks last non-empty raw line"
    )
    checkEqual(
        KarakosLogic.sanitizedDetailLine(from: [#"{"step":"dl","status":"failed","text":"Download failed","percent":null}"#]),
        "Download failed",
        "extracts text from json progress line"
    )
    checkEqual(
        KarakosLogic.sanitizedDetailLine(from: ["npm: no network", #"{"step":"dl","status":"failed","text":"Download failed","percent":null}"#]),
        "npm: no network",
        "prefers a tool's own line over the sentence that the window already shows"
    )
    checkEqual(KarakosLogic.sanitizedDetailLine(from: []), "", "empty returns empty")
}

// 12. cliRenderOptions
do {
    let req = KarakosLogic.cliRenderOptions(from: ["Karakos", "--state", "size", "--render", "out.png"])
    checkEqual(req, RenderRequest(stateName: "size", outputPath: "out.png"), "parse render options")
    check(KarakosLogic.cliRenderOptions(from: ["Karakos"]) == nil, "no render options returns nil")
    check(KarakosLogic.cliRenderOptions(from: ["Karakos", "--state", "size"]) == nil, "incomplete render options returns nil")
}

// 13. Copy sanity checks & safeWebURL
do {
    for st in AppState.allCases {
        check(!Copy.heading(for: st).isEmpty, "heading non-empty for \(st.rawValue)")
        check(!Copy.body(for: st).isEmpty, "body non-empty for \(st.rawValue)")
    }
    checkEqual(Copy.menuQuitIcon, "Quit menu bar icon", "exact mac quit menu copy")
    checkEqual(Copy.lanLabel, "Open the dashboard from other devices at home", "exact lan label copy")
    checkEqual(Copy.lanHelp, "They still need its password.", "exact lan help copy")
    check(KarakosLogic.safeWebURL(from: "http://127.0.0.1:3000") != nil, "http url allowed")
    check(KarakosLogic.safeWebURL(from: "file:///etc/passwd") == nil, "file url rejected")
}

// 14. the choice at launch, in each combination
do {
    func s(_ state: String) -> VMStatus {
        let base = VMStatus.example
        return VMStatus(state: state, setupDone: true, dashboardURL: base.dashboardURL,
                        version: base.version, defaults: base.defaults, host: base.host)
    }
    let none = s("absent")
    for stored in [InstallKind.vm, InstallKind.local, nil] {
        let name = stored?.rawValue ?? "nothing"
        check(KarakosLogic.installedKind(vm: none, local: none, stored: stored) == nil, "neither, stored \(name)")
        check(KarakosLogic.installedKind(vm: nil, local: nil, stored: stored) == nil, "no answer, stored \(name)")
        for state in ["running", "stopped", "starting"] {
            checkEqual(KarakosLogic.installedKind(vm: s(state), local: none, stored: stored), .vm, "vm only (\(state)), stored \(name)")
            checkEqual(KarakosLogic.installedKind(vm: none, local: s(state), stored: stored), .local, "local only (\(state)), stored \(name)")
        }
        checkEqual(KarakosLogic.installedKind(vm: nil, local: s("running"), stored: stored), .local, "local, vm unread, stored \(name)")
        checkEqual(KarakosLogic.installedKind(vm: s("running"), local: nil, stored: stored), .vm, "vm, local unread, stored \(name)")
    }
    checkEqual(KarakosLogic.installedKind(vm: s("running"), local: s("stopped"), stored: .local), .local, "both, stored local")
    checkEqual(KarakosLogic.installedKind(vm: s("running"), local: s("stopped"), stored: .vm), .vm, "both, stored vm")
    checkEqual(KarakosLogic.installedKind(vm: s("running"), local: s("stopped"), stored: nil), .vm, "both, nothing stored")
}

// 15. the script and the arguments for each kind
do {
    checkEqual(KarakosLogic.script(for: .vm).path, "bin/vm/karakos-vm.sh", "vm script")
    checkEqual(KarakosLogic.script(for: .vm).override, "KARAKOS_VM_SCRIPT", "vm script variable")
    checkEqual(KarakosLogic.script(for: .local).path, "bin/mac/karakos-local.sh", "local script")
    checkEqual(KarakosLogic.script(for: .local).override, "KARAKOS_LOCAL_SCRIPT", "local script variable")
    checkEqual(KarakosLogic.buildLocalCreateArguments(lan: false, folders: []),
               ["create", "--progress-json"], "local args, no folders")
    checkEqual(KarakosLogic.buildLocalCreateArguments(lan: true, folders: ["Documents", "Desktop"]),
               ["create", "--progress-json", "--lan", "--ask-folders", "Desktop,Documents"], "local args with lan and folders")
    checkEqual(KarakosLogic.buildLocalCreateArguments(lan: false, folders: ["Downloads", "Music"]),
               ["create", "--progress-json", "--ask-folders", "Downloads"], "only the three names")
    checkEqual(GuardedFolder.all.filter(\.checked).map(\.name), ["Desktop", "Documents"], "checked at the start")
    checkEqual(KarakosLogic.buildCreateArguments(memory: 4, disk: 30, cpus: 2, lan: false).contains("--ask-folders"), false, "no folders for the vm")
    checkEqual(KarakosLogic.buildUninstallArguments(), ["uninstall", "--yes", "--progress-json"], "uninstall is the same")
}

// 16. the order of the windows
do {
    func order(_ kind: InstallKind) -> [AppState] {
        var states: [AppState] = [.welcome]
        while let next = KarakosLogic.nextState(after: states[states.count - 1], kind: kind) {
            states.append(next)
        }
        return states
    }
    checkEqual(order(.vm), [.welcome, .whereToLive, .folders, .progress, .browser, .done], "vm order")
    checkEqual(order(.local), [.welcome, .whereToLive, .foldersLocal, .progress, .browser, .done], "local order")
    checkEqual(KarakosLogic.previousState(before: .whereToLive), .welcome, "back from where")
    checkEqual(KarakosLogic.previousState(before: .foldersLocal), .whereToLive, "back from folders")
    checkEqual(KarakosLogic.previousState(before: .folders), .whereToLive, "back from the shared folders")
    checkEqual(AppState.folders.windowHeight, 440, "shared folders height")
    checkEqual(AppState.manage.windowHeight, 440, "manage height")
    checkEqual(AppState.restarting.windowHeight, 344, "restarting height")
    checkEqual(AppState.welcome.windowHeight, 440, "welcome height")
    checkEqual(AppState.whereToLive.windowHeight, 500, "where height")
    checkEqual(AppState.foldersLocal.windowHeight, 440, "folders height")
    checkEqual(AppState.progress.windowHeight, 344, "progress height")
    checkEqual(Layout.windowWidth, 520, "window width")
}

// 17. no Local Install text speaks of a virtual machine or another system
do {
    var texts: [String] = []
    for state in [AppState.foldersLocal, .progress, .browser, .done, .failed, .unsupported, .uninstall, .removing, .gone] {
        texts.append(Copy.heading(for: state, kind: .local))
        texts.append(Copy.body(for: state, kind: .local, accountName: "maya"))
    }
    texts += [Copy.cardTitle(for: .local), Copy.cardText(for: .local), Copy.removingWait(for: .local),
              Copy.foldersEverythingElse, Copy.foldersProgramName, Copy.cancelHeading, Copy.cancelBody,
              Copy.browserWait, Copy.setupPageMissing, Copy.uninstallFailed, Copy.startFailed, Copy.noStatus,
              Copy.confirmLabel]
    texts += Copy.exampleProgressSteps(for: .local).map(\.text)
    for text in texts {
        for word in ["virtual machine", "linux", "ubuntu"] {
            check(!text.lowercased().contains(word), "local text must not say \(word): \(text)")
        }
    }
    check(!Copy.body(for: .failed, kind: .vm).contains("Ubuntu"), "failure text names no download")
    check(Copy.body(for: .uninstall, kind: .vm).contains("virtual machine"), "vm uninstall names the virtual machine")
    checkEqual(Copy.body(for: .whereToLive, accountName: "maya"), "Both run in your own account, maya.", "account name")
    checkEqual(Copy.accountName(full: "Maya Example", short: "maya"), "Maya Example", "full name first")
    checkEqual(Copy.accountName(full: "", short: "maya"), "maya", "short name when empty")
}

// 18. render names
do {
    let a = KarakosLogic.renderTarget("where-local-dark")
    check(a.state == "where" && a.kind == .local && a.dark, "where-local-dark")
    let b = KarakosLogic.renderTarget("folders-local")
    check(b.state == "folders-local" && b.kind == .local && !b.dark, "folders-local is a state of its own")
    let c = KarakosLogic.renderTarget("menu-running-dark")
    check(c.state == "menu-running" && c.kind == .vm && c.dark, "menu-running-dark")
    for name in ["welcome", "where", "folders-local", "size", "progress"] {
        check(AppState(rawValue: KarakosLogic.renderTarget(name).state) != nil, "\(name) is a state")
    }
}

// 19. arguments for the shared folders
do {
    let rows = [
        FolderRow(name: "Recipes", path: "/Users/maya/Documents/Recipes", level: .change),
        FolderRow(id: "0a1b2c3d", name: "Music", path: "/Users/maya/Music"),
        FolderRow(name: "a: b", path: "/Users/maya/a: b"),
    ]
    checkEqual(
        KarakosLogic.buildCreateArguments(memory: 4, disk: 30, cpus: 2, lan: false, folders: rows),
        ["create", "--memory", "4", "--disk", "30", "--cpus", "2", "--progress-json",
         "--folder", "change:/Users/maya/Documents/Recipes", "--folder", "look:/Users/maya/a: b"],
        "create takes the chosen folders that are not listed yet"
    )
    checkEqual(FolderRow(name: "x", path: "/x").level, .look, "a new row starts with look only")
    checkEqual(KarakosLogic.folderListArguments(), ["folders", "list", "--json"], "list args")
    checkEqual(KarakosLogic.folderCheckArguments(path: "/a", others: []), ["folders", "check", "/a"], "check args")
    checkEqual(KarakosLogic.folderCheckArguments(path: "/a", others: ["/b", "/c"]),
               ["folders", "check", "/a", "--with", "/b", "--with", "/c"], "check args with others")
    checkEqual(KarakosLogic.folderAddArguments(path: "/a", level: .look), ["folders", "add", "/a", "--level", "look"], "add args")
    checkEqual(KarakosLogic.folderSetArguments(id: "0a1b2c3d", level: .change),
               ["folders", "set", "0a1b2c3d", "--level", "change"], "set args")
    checkEqual(KarakosLogic.folderRemoveArguments(id: "0a1b2c3d"), ["folders", "remove", "0a1b2c3d"], "remove args")
    for change in [FolderChange.add(["Recipes"]), .raise("Recipes")] {
        checkEqual(KarakosLogic.folderApplyArguments(for: change),
                   ["folders", "apply", "--progress-json", "--when-idle"], "more access waits: \(change)")
    }
    for change in [FolderChange.lower("Recipes"), .remove("Recipes")] {
        checkEqual(KarakosLogic.folderApplyArguments(for: change),
                   ["folders", "apply", "--progress-json"], "less access does not wait: \(change)")
    }
    checkEqual(KarakosLogic.restartSteps(for: .add(["Recipes"])).map(\.step), ["idle"], "a change that waits shows no restart yet")
    checkEqual(KarakosLogic.restartSteps(for: .remove("Recipes")).map(\.step), ["restart"], "a removal restarts at once")
    checkEqual(KarakosLogic.stateFromExitCode(7, setupDone: false), .browser, "a folder that failed does not stop the installation")
    checkEqual(KarakosLogic.stateFromExitCode(3, setupDone: false), .failed, "a refused folder stops it")
}

// 20. reading `folders list --json`
do {
    let raw = #"[{"id":"0a1b2c3d","level":"change","name":"Recipes","path":"/Users/maya/Documents/Recipes","mount":"Recipes","since":"2026-05-01","state":"ok"},{"id":"11112222","level":"look","name":"Old \"one\"","path":"/Volumes/Disk/Old \"one\"","mount":"Old--one-","since":"2026-05-02","state":"missing"}]"#
    let list = KarakosLogic.parseFolderList(raw)
    checkEqual(list?.count, 2, "two folders")
    checkEqual(list?.first?.level, .change, "level")
    checkEqual(list?.last?.name, "Old \"one\"", "quotes in a name")
    checkEqual(list.map { $0.map(FolderRow.init).map(\.missing) }, [false, true], "missing rows")
    checkEqual(list.map { $0.map(FolderRow.init).map(\.id) }, ["0a1b2c3d", "11112222"], "rows keep the id")
    checkEqual(KarakosLogic.parseFolderList("[]")?.count, 0, "empty list")
    check(KarakosLogic.parseFolderList("Error: x") == nil, "not a list")
    check(KarakosLogic.parseFolderList(#"[{"id":"1","level":"write","name":"","path":"","mount":"","since":"","state":"ok"}]"#) == nil, "unknown level")
}

// 21. a status with and without the number of folders
do {
    let base = #""state":"running","setup_done":true,"dashboard_url":"","version":"1","defaults":{"memory":4,"disk":30,"cpus":2},"host":{"memory":16,"disk_free":212,"cpus":8}"#
    checkEqual(KarakosLogic.parseStatusJSON("{\(base)}")?.state, "running", "status without folders")
    check(KarakosLogic.parseStatusJSON("{\(base)}")?.folders == nil, "no number")
    checkEqual(KarakosLogic.parseStatusJSON("{\(base),\"folders\":2}")?.folders, 2, "status with folders")
}

// 22. paths and refusals
do {
    checkEqual(KarakosLogic.tildePath("/Users/maya/Documents", home: "/Users/maya"), "~/Documents", "tilde")
    checkEqual(KarakosLogic.tildePath("/Users/maya", home: "/Users/maya"), "~", "the home folder")
    checkEqual(KarakosLogic.tildePath("/Users/mayadoe/x", home: "/Users/maya"), "/Users/mayadoe/x", "another account")
    checkEqual(KarakosLogic.refusalText(Copy.protectedSentence + "\n"), Copy.blockedBody, "protected place")
    checkEqual(KarakosLogic.refusalText("This folder overlaps Recipes, which is shared already.\n"),
               "This folder overlaps Recipes, which is shared already.", "overlap sentence")
    checkEqual(KarakosLogic.refusalText(""), Copy.blockedBody, "no sentence")
}

// 23. the menu
do {
    typealias Entry = KarakosLogic.MenuEntry
    func titles(_ entries: [Entry]) -> [String] {
        entries.map {
            switch $0 {
            case .status(let text): return text
            case .separator: return "-"
            case .item(let title, _, let enabled): return enabled ? title : "(\(title))"
            }
        }
    }
    checkEqual(titles(KarakosLogic.menuEntries(state: .running, kind: .vm)),
               ["Karakos is running", "Open dashboard", "Shared folders…", "Answer from another device…", "-", "Stop", "-",
                "Uninstall…", "Quit menu bar icon"],
               "running menu")
    checkEqual(titles(KarakosLogic.menuEntries(state: .running, kind: .vm, restart: .add(["Family photos"]))),
               ["Restarting to add Family photos…", "-", "Shared folders…", "-", "(Stop)", "(Uninstall…)", "Quit menu bar icon"],
               "restarting menu")
    checkEqual(titles(KarakosLogic.menuEntries(state: .stopped, kind: .vm, restart: .remove("Recipes")))[0],
               "Restarting the virtual machine…", "a removal adds nothing")
    for state in MenuBarState.allCases {
        check(!titles(KarakosLogic.menuEntries(state: state, kind: .local)).contains(Copy.menuSharedFolders),
              "no shared folders with Local Install (\(state.rawValue))")
        check(!titles(KarakosLogic.menuEntries(state: state, kind: .local)).contains(Copy.menuAnswerElsewhere),
              "nothing from another device with Local Install (\(state.rawValue))")
    }
    checkEqual(Copy.restartingHeading(for: .add(["Family photos"])), "Adding Family photos", "adding heading")
    checkEqual(Copy.restartingHeading(for: .add(["a", "b"])), "Adding 2 folders", "two folders")
}

// 24. reading `folders requests --json`
do {
    func line(_ requests: [String], stops: [String] = []) -> String {
        "{\"requests\":[\(requests.joined(separator: ","))],\"stops\":[\(stops.joined(separator: ","))]}"
    }
    func entry(id: String = #""0123456789""#, agent: String = #""Hearth""#, folder: String = #""Recipes""#,
               level: String = #""look""#, reason: String = #""To plan.""#) -> String {
        "{\"id\":\(id),\"agent\":\(agent),\"folder\":\(folder),\"level\":\(level),\"reason\":\(reason),\"asked_at\":\"2026-01-05T10:00:00Z\"}"
    }
    func ids(_ output: String) -> [String]? {
        KarakosLogic.parseFolderRequests(output)?.requests.map(\.id)
    }

    let good = KarakosLogic.parseFolderRequests(line([entry()]) + "\n\n")?.requests.first
    checkEqual(good?.agent, "Hearth", "agent")
    checkEqual(good?.folder, "Recipes", "folder")
    checkEqual(good?.level, .look, "level")
    checkEqual(good?.reason, "To plan.", "reason")
    check(good?.askedAt != nil, "asked at")
    check(KarakosLogic.parseFolderRequests(line([entry(folder: "null")]))?.requests.first?.folder == nil, "no name")

    for (bad, what) in [
        (entry(id: #""012345678""#), "short id"), (entry(id: #""0123456789a""#), "long id"),
        (entry(id: #""ABCDEF0123""#), "upper case id"), (entry(id: #""--help0000""#), "an option as id"),
        (entry(id: "123456789"), "a number as id"), (entry(level: #""write""#), "unknown level"),
        (entry(level: "1"), "a number as level"), (entry(agent: "null"), "no agent"),
        (entry(agent: "[]"), "a list as agent"), (entry(folder: "7"), "a number as folder"),
        (entry(reason: "{}"), "an object as reason"), ("\"text\"", "a text as request"), ("null", "null as request"),
    ] {
        checkEqual(ids(line([bad, entry(id: #""aaaaaaaaaa""#)])), ["aaaaaaaaaa"], "dropped alone: \(what)")
    }

    let many = (1...5).map { entry(id: "\"000000000\($0)\"") }
    checkEqual(ids(line(many)), ["0000000001", "0000000002", "0000000003"], "at most 3")
    checkEqual(ids(line([entry(), entry()])), ["0123456789"], "one of each id")
    checkEqual(ids(line(many) + "\n0000000001 0000000003\n"), ["0000000002", "0000000004", "0000000005"],
               "answered ones are hidden")

    for bad in ["", "Error: x", "[]", "{}", #"{"requests":{},"stops":[]}"#, #"{"requests":[]}"#,
                String(line([entry()]).dropLast()), "noise\n" + line([entry()])] {
        check(KarakosLogic.parseFolderRequests(bad) == nil, "cannot be read: \(bad.prefix(40))")
    }
    check(KarakosLogic.parseFolderRequests(line([entry(reason: "\"\(String(repeating: "x", count: 200_000))\"")])) == nil,
          "huge output")

    let long = String(repeating: "e\u{301}", count: 400)
    let clipped = KarakosLogic.parseFolderRequests(line([entry(agent: "\"\(long)\"", folder: "\"\(long)\"", reason: "\"\(long)\"")]))?.requests.first
    checkEqual(clipped?.agent.unicodeScalars.count, 60, "agent at most 60")
    checkEqual(clipped?.folder?.unicodeScalars.count, 80, "folder at most 80")
    checkEqual(clipped?.reason.unicodeScalars.count, 300, "reason at most 300")

    checkEqual(KarakosLogic.cleanText("a\nb\tc\u{0}d\u{7F}e\u{85}f\u{2028}g\u{2029}h", limit: 80), "a b c d e f g h",
               "controls and breaks become spaces")
    for mark in ["\u{061C}", "\u{200B}", "\u{200F}", "\u{202A}", "\u{202E}", "\u{2060}", "\u{2066}", "\u{2069}", "\u{FEFF}"] {
        checkEqual(KarakosLogic.cleanText("a\(mark)b", limit: 80), "ab",
                   "mark \(mark.unicodeScalars.first!.value) removed")
    }
    let hidden = KarakosLogic.parseFolderRequests(line([entry(agent: #""\u202e\u200b ""#, folder: #""\ufeff""#)]))?.requests.first
    checkEqual(hidden?.agent, "Karakos", "an empty name")
    check(hidden != nil && hidden?.folder == nil, "an empty folder name is none")

    let stops = KarakosLogic.parseFolderRequests(line([], stops: [
        #"{"id":"0123456789","mount":"Recipes"}"#, #"{"id":"nope","mount":"Recipes"}"#,
        #"{"id":"aaaaaaaaaa","mount":7}"#, #"{"id":"bbbbbbbbbb","mount":""}"#, "3",
    ]))?.stops
    checkEqual(stops, [FolderStop(id: "0123456789", mount: "Recipes")], "stops")

    check(KarakosLogic.folderRequestsUnanswered("Warning: the virtual machine gave no answer about folder requests.\n"), "no answer")
    check(!KarakosLogic.folderRequestsUnanswered(""), "an answer")
}

// 25. the menu with a waiting request
do {
    typealias Entry = KarakosLogic.MenuEntry
    func titles(_ entries: [Entry]) -> [String] {
        entries.map {
            switch $0 {
            case .status(let text): return text
            case .separator: return "-"
            case .item(let title, _, let enabled): return enabled ? title : "(\(title))"
            }
        }
    }
    let asking = KarakosLogic.menuEntries(state: .running, kind: .vm, asking: "Hearth")
    checkEqual(titles(asking),
               ["Hearth asks for a folder", "Answer…", "-", "Open dashboard", "Shared folders…",
                "Answer from another device…", "-", "Stop", "-", "Uninstall…", "Quit menu bar icon"], "menu with a request")
    checkEqual(asking[1], .item(title: "Answer…", action: .answer, enabled: true), "answer first")
    checkEqual(asking[3], .item(title: "Open dashboard", action: .dashboard, enabled: true), "dashboard after it")
    checkEqual(KarakosLogic.menuShown(state: .running, kind: .vm, asking: "Hearth"), .asks, "the icon asks")
    checkEqual(titles(KarakosLogic.menuEntries(state: .running, kind: .vm, restart: .add(["Recipes"]), asking: "Hearth")),
               titles(KarakosLogic.menuEntries(state: .running, kind: .vm, restart: .add(["Recipes"]))),
               "during a restart the menu stays")
    checkEqual(titles(KarakosLogic.menuEntries(state: .running, kind: .local, asking: "Hearth")),
               titles(KarakosLogic.menuEntries(state: .running, kind: .local)), "nothing with Local Install")
    for state in [MenuBarState.stopped, .starting, .setup, .trouble] {
        checkEqual(KarakosLogic.menuShown(state: state, kind: .vm, asking: "Hearth"), state,
                   "only a running machine asks (\(state.rawValue))")
    }
    check(MenuBarState.asks.showsQuestion && !MenuBarState.asks.showsBadge && MenuBarState.asks.showsRays, "the ? icon")
}

// 26. the window of a request: its button and its note
do {
    let look = FolderRequest(id: "0123456789", agent: "Hearth", folder: "Recipes", level: .look, reason: "r")
    func listed(_ level: FolderLevel, _ state: String = "ok") -> SharedFolder {
        SharedFolder(id: "0a1b2c3d", level: level, name: "Recipes", path: "/Users/maya/Recipes",
                     mount: "Recipes", since: "2026-05-01", state: state)
    }
    func form(_ entry: SharedFolder?, level: FolderLevel) -> RequestForm {
        var made = RequestForm(look, chosen: ChosenFolder(name: "Recipes", path: "/Users/maya/Recipes", listed: entry))
        made.level = level
        return made
    }
    let none = RequestForm(look)
    checkEqual(none.level, .look, "starts with the asked level")
    checkEqual(none.allowTitle, "Allow and restart", "title before a choice")
    check(!none.canAllow && none.canRefuse, "off before a choice")
    checkEqual(none.note, "Hearth cannot see the names of your folders, so it asks you to pick.", "note before a choice")

    for (entry, level, grant, title, what) in [
        (nil, FolderLevel.look, FolderGrant.add, "Allow and restart", "not listed"),
        (listed(.look), .look, .shared(id: "0a1b2c3d"), "Allow", "listed with enough access"),
        (listed(.change), .look, .shared(id: "0a1b2c3d"), "Allow", "listed with more access"),
        (listed(.change), .change, .shared(id: "0a1b2c3d"), "Allow", "listed with the same access"),
        (listed(.look), .change, .raise(id: "0a1b2c3d"), "Allow and restart", "a level to raise"),
        (listed(.look, "pending"), .look, .apply(id: "0a1b2c3d"), "Allow and restart", "listed and not mounted yet"),
    ] as [(SharedFolder?, FolderLevel, FolderGrant, String, String)] {
        let made = form(entry, level: level)
        checkEqual(made.grant, grant, "grant: \(what)")
        checkEqual(made.allowTitle, title, "title: \(what)")
        check(made.canAllow, "on: \(what)")
        checkEqual(made.note, title == "Allow"
            ? "This folder is shared already. Nothing restarts."
            : "To add a folder, the virtual machine restarts. Karakos waits until Hearth has finished its current work.",
                   "note: \(what)")
    }

    var ended = form(nil, level: .look)
    ended.ended = true
    check(!ended.canAllow && !ended.canRefuse, "an ended request takes no answer")
    var busy = form(nil, level: .look)
    busy.busy = true
    check(!busy.canAllow && !busy.canRefuse, "no second press")
    checkEqual(Copy.requestEnded, "This request has ended. Nothing was changed.", "ended text")

    let same: (String, String) -> Bool = { $0.lowercased() == $1.lowercased() }
    checkEqual(KarakosLogic.listedFolder(at: "/users/maya/recipes", in: [listed(.look)], same: same)?.id, "0a1b2c3d",
               "another spelling of the same folder")
    check(KarakosLogic.listedFolder(at: "/Users/maya/Recipes", in: [listed(.look, "missing")], same: same) == nil,
          "a folder that is not found is not it")
    check(KarakosLogic.listedFolder(at: "/Users/maya/Music", in: [listed(.look)], same: same) == nil, "another folder")
}

// 27. arguments and texts of a request
do {
    checkEqual(KarakosLogic.folderRequestsArguments(), ["folders", "requests", "--json"], "requests args")
    checkEqual(KarakosLogic.folderSettleArguments(id: "0123456789", answer: .allowed(folderID: "0a1b2c3d", later: true)),
               ["folders", "settle", "0123456789", "allowed", "0a1b2c3d", "--later"], "later args")
    checkEqual(KarakosLogic.folderSettleArguments(id: "0123456789", answer: .allowed(folderID: "0a1b2c3d", later: false)),
               ["folders", "settle", "0123456789", "allowed", "0a1b2c3d"], "allowed args")
    checkEqual(KarakosLogic.folderSettleArguments(id: "0123456789", answer: .refused),
               ["folders", "settle", "0123456789", "refused"], "refused args")
    checkEqual(KarakosLogic.folderSettleArguments(id: "0123456789", answer: .failed),
               ["folders", "settle", "0123456789", "failed"], "failed args")
    checkEqual(KarakosLogic.folderStopsArguments(), ["folders", "stops", "--progress-json"], "stops args")
    check(KarakosLogic.isFolderID("0a1b2c3d") && !KarakosLogic.isFolderID("--level"), "folder id")
    checkEqual(KarakosLogic.askTitle(FolderRequest(id: "0123456789", agent: "Hearth", folder: "Family photos",
                                                   level: .look, reason: "r")), "Hearth asks for Family photos", "row")
    checkEqual(KarakosLogic.askTitle(FolderRequest(id: "0123456789", agent: "Hearth", folder: nil,
                                                   level: .look, reason: "r")), "Hearth asks for a folder", "row without a name")
    checkEqual(Copy.askedForName("Recipes"), "\"Recipes\" is what it asked for", "asked name")
    checkEqual(Copy.unknownName("Hearth"), "Hearth does not know its name", "unknown name")
    checkEqual(Copy.panelMessage("Hearth", folder: "Recipes"), "Hearth asks for \"Recipes\"", "panel with a name")
    checkEqual(Copy.panelMessage("Hearth", folder: nil), "Choose the folder for Hearth", "panel without")
}

// MARK: - Approval from another device

func b64(_ data: Data) -> String { Base64URL.encode(data) }
func unb64(_ text: String) -> Data { Base64URL.decode(text)! }
func hash(_ text: String) -> Data { Data(SHA256.hash(data: Data(text.utf8))) }

/// Writes the CBOR that a passkey sends.
func cbor(_ value: CBORValue) -> Data {
    func head(_ major: UInt8, _ argument: Int) -> Data {
        if argument < 24 { return Data([major << 5 | UInt8(argument)]) }
        if argument < 256 { return Data([major << 5 | 24, UInt8(argument)]) }
        return Data([major << 5 | 25, UInt8(argument >> 8), UInt8(argument & 0xFF)])
    }
    switch value {
    case .int(let number): return number >= 0 ? head(0, number) : head(1, -1 - number)
    case .bytes(let data): return head(2, data.count) + data
    case .text(let text): return head(3, text.utf8.count) + Data(text.utf8)
    case .array(let items): return items.reduce(head(4, items.count)) { $0 + cbor($1) }
    case .map(let map):
        return map.reduce(head(5, map.count)) { out, entry in
            let key: CBORValue
            switch entry.key {
            case .int(let number): key = .int(number)
            case .text(let text): key = .text(text)
            }
            return out + cbor(key) + cbor(entry.value)
        }
    case .bool(let flag): return Data([flag ? 0xF5 : 0xF4])
    case .null: return Data([0xF6])
    }
}

/// What a test changes to make a ceremony wrong in one way.
struct Forge {
    var type: String?
    var challenge: Data?
    var origin: String?
    var rpID: String?
    var flags: UInt8?
    var count: UInt32?
    var algorithm = -7
    var offCurve = false
    var crossOrigin = false
    var format = "none"
    var statedLength: Int?
    var trailing = Data()
    var signWith: P256.Signing.PrivateKey?
}

/// A passkey in software.
final class SoftPasskey {
    let key = P256.Signing.PrivateKey()
    let credentialID = ApprovalStore.secureRandom(32)
    var userHandle = Data()
    var count: UInt32 = 0

    private func client(_ type: String, _ challenge: Data, _ origin: String, _ forge: Forge) -> Data {
        let values: [String: Any] = ["type": forge.type ?? type, "challenge": b64(forge.challenge ?? challenge),
                                     "origin": forge.origin ?? origin, "crossOrigin": forge.crossOrigin]
        return try! JSONSerialization.data(withJSONObject: values)
    }

    private func authData(_ rpID: String, _ flags: UInt8, _ count: UInt32, _ forge: Forge) -> Data {
        var data = hash(forge.rpID ?? rpID)
        data.append(forge.flags ?? flags)
        withUnsafeBytes(of: (forge.count ?? count).bigEndian) { data.append(contentsOf: $0) }
        return data
    }

    func register(_ challenge: Data, origin: String, rpID: String, _ forge: Forge = Forge()) -> (client: Data, attestation: Data) {
        let point = key.publicKey.x963Representation
        let x = Data(point.dropFirst().prefix(32))
        var y = Data(point.suffix(32))
        if forge.offCurve { y[y.startIndex + 31] ^= 1 }
        var data = authData(rpID, 0x45, 0, forge)
        data.append(Data(count: 16))
        let length = forge.statedLength ?? credentialID.count
        data.append(contentsOf: [UInt8(length >> 8), UInt8(length & 0xFF)])
        data.append(credentialID)
        data.append(cbor(.map([.int(1): .int(2), .int(3): .int(forge.algorithm), .int(-1): .int(1),
                               .int(-2): .bytes(x), .int(-3): .bytes(y)])))
        data.append(forge.trailing)
        let object = cbor(.map([.text("fmt"): .text(forge.format), .text("attStmt"): .map([:]),
                                .text("authData"): .bytes(data)]))
        return (client("webauthn.create", challenge, origin, forge), object)
    }

    func assert(_ challenge: Data, origin: String, rpID: String,
                _ forge: Forge = Forge()) -> (client: Data, authData: Data, signature: Data) {
        count += 1
        let json = client("webauthn.get", challenge, origin, forge)
        let data = authData(rpID, 0x05, count, forge) + forge.trailing
        let signed = data + Data(SHA256.hash(data: json))
        let signature = try! (forge.signWith ?? key).signature(for: signed).derRepresentation
        return (json, data, signature)
    }
}

// 28. checking a passkey (WebAuthn 7.1 and 7.2)
do {
    let origin = "https://mac.example", rpID = "mac.example"
    let challenge = ApprovalStore.secureRandom(32)
    let expected = Passkey.Expected(challenge: challenge, origin: origin, rpID: rpID)
    let passkey = SoftPasskey()

    func register(_ forge: Forge = Forge()) -> Result<Passkey.Registration, PasskeyFailure> {
        let made = passkey.register(challenge, origin: origin, rpID: rpID, forge)
        return Passkey.verifyRegistration(clientDataJSON: made.client, attestationObject: made.attestation,
                                          expected: expected)
    }
    func refusedRegistration(_ what: String, _ failure: PasskeyFailure, _ change: (inout Forge) -> Void) {
        var forge = Forge()
        change(&forge)
        checkEqual(register(forge), .failure(failure), "registration: \(what)")
    }
    checkEqual(register(), .success(Passkey.Registration(credentialID: passkey.credentialID,
                                                        publicKey: passkey.key.publicKey.x963Representation,
                                                        signCount: 0)), "registration: good")
    refusedRegistration("wrong challenge", .challenge) { $0.challenge = ApprovalStore.secureRandom(32) }
    refusedRegistration("wrong origin", .origin) { $0.origin = "https://mac.example.evil.example" }
    refusedRegistration("wrong type", .type) { $0.type = "webauthn.get" }
    refusedRegistration("wrong host hash", .hostHash) { $0.rpID = "other.example" }
    refusedRegistration("another algorithm", .algorithm) { $0.algorithm = -257 }
    refusedRegistration("a point that is not on the curve", .key) { $0.offCurve = true }
    refusedRegistration("no user verification", .userNotVerified) { $0.flags = 0x41 }
    refusedRegistration("no user presence", .userNotPresent) { $0.flags = 0x44 }
    refusedRegistration("backed up but not eligible", .backupState) { $0.flags = 0x55 }
    refusedRegistration("no credential data", .credentialData) { $0.flags = 0x05 }
    refusedRegistration("a longer id than stated", .credentialData) { $0.statedLength = 1023 }
    refusedRegistration("a shorter id than stated", .credentialData) { $0.statedLength = 31 }
    refusedRegistration("an id over 1023 bytes", .credentialData) { $0.statedLength = 1024 }
    refusedRegistration("bytes after the key", .authData) { $0.trailing = Data([0]) }
    refusedRegistration("in a frame of another origin", .crossOrigin) { $0.crossOrigin = true }
    refusedRegistration("another attestation", .attestation) { $0.format = "packed" }

    let publicKey = passkey.key.publicKey.x963Representation
    func signIn(_ forge: Forge = Forge(), stored: UInt32 = 0) -> Result<UInt32, PasskeyFailure> {
        let made = passkey.assert(challenge, origin: origin, rpID: rpID, forge)
        return Passkey.verifyAssertion(clientDataJSON: made.client, authenticatorData: made.authData,
                                       signature: made.signature, publicKey: publicKey, signCount: stored,
                                       expected: expected)
    }
    func refusedAssertion(_ what: String, _ failure: PasskeyFailure, stored: UInt32 = 0,
                          _ change: (inout Forge) -> Void) {
        var forge = Forge()
        change(&forge)
        checkEqual(signIn(forge, stored: stored), .failure(failure), "assertion: \(what)")
    }
    checkEqual(signIn(Forge(count: 7)), .success(7), "assertion: good")
    checkEqual(signIn(Forge(count: 0)), .success(0), "assertion: a passkey without a counter")
    refusedAssertion("wrong challenge", .challenge) { $0.challenge = ApprovalStore.secureRandom(32) }
    refusedAssertion("wrong origin", .origin) { $0.origin = "http://mac.example" }
    refusedAssertion("wrong type", .type) { $0.type = "webauthn.create" }
    refusedAssertion("wrong host hash", .hostHash) { $0.rpID = "other.example" }
    refusedAssertion("wrong signature", .signature) { $0.signWith = P256.Signing.PrivateKey() }
    refusedAssertion("no user verification", .userNotVerified) { $0.flags = 0x01 }
    refusedAssertion("no user presence", .userNotPresent) { $0.flags = 0x04 }
    refusedAssertion("credential data", .authData) { $0.flags = 0x45 }
    refusedAssertion("bytes after the data", .authData) { $0.trailing = Data([0]) }
    refusedAssertion("in a frame of another origin", .crossOrigin) { $0.crossOrigin = true }
    refusedAssertion("a counter that goes back", .counter, stored: 9) { $0.count = 8 }
    refusedAssertion("a counter that stands", .counter, stored: 9) { $0.count = 9 }
    refusedAssertion("a counter that falls to 0", .counter, stored: 9) { $0.count = 0 }
}

// 29. a ceremony of a real browser (Chromium with its virtual passkey)
do {
    let origin = "https://localhost:60323"
    let registration = unb64("eyJ0eXBlIjoid2ViYXV0aG4uY3JlYXRlIiwiY2hhbGxlbmdlIjoiaWpMZFV4V0V4TjJWXzNYZDd6VTIycEp5Wm5HU2Znbk5qMGhpN01LRldMRSIsIm9yaWdpbiI6Imh0dHBzOi8vbG9jYWxob3N0OjYwMzIzIiwiY3Jvc3NPcmlnaW4iOmZhbHNlfQ")
    let made = Passkey.verifyRegistration(
        clientDataJSON: registration,
        attestationObject: unb64("o2NmbXRkbm9uZWdhdHRTdG10oGhhdXRoRGF0YVikSZYN5YgOjGh0NBcPZHZgW4_krrmihjLHmVzzuoMdl2NFAAAAAQECAwQFBgcIAQIDBAUGBwgAIPwJuI25QsZLy9z2NvbxVDi-FuNSHvdWUjb2_ZYwRjyCpQECAyYgASFYIKjlbkpy5djMS-bBVFjZ1R4tslhDX1Y7bgiaQZy1kHh1IlggqBTXr1eslyh-0Q4Qd1IEGlzmsFc1EZrqL7UKIERibck"),
        expected: Passkey.Expected(challenge: Passkey.challenge(of: registration)!, origin: origin, rpID: "localhost"))
    guard case .success(let credential) = made else {
        check(false, "browser registration: \(made)")
        exit(1)
    }
    checkEqual(b64(credential.credentialID), "_Am4jblCxkvL3PY29vFUOL4W41Ie91ZSNvb9ljBGPII", "browser credential id")
    let client = unb64("eyJ0eXBlIjoid2ViYXV0aG4uZ2V0IiwiY2hhbGxlbmdlIjoiTjZSUVZwbGxuaTc3WjJHSUZPVWRwNnluUkNtTFBvQ2RtTjNKQ202X1VOayIsIm9yaWdpbiI6Imh0dHBzOi8vbG9jYWxob3N0OjYwMzIzIiwiY3Jvc3NPcmlnaW4iOmZhbHNlfQ")
    let count = Passkey.verifyAssertion(
        clientDataJSON: client, authenticatorData: unb64("SZYN5YgOjGh0NBcPZHZgW4_krrmihjLHmVzzuoMdl2MFAAAAAg"), signature: unb64("MEUCIQDIBgbzdt1Z8bvecmtLgnEISQAqfCLFp2qpQGd_bsqARQIgN9KVK0Itro5ToA6EcKVaSeps5lghn0sS4oo0Ecgr4NM"),
        publicKey: credential.publicKey, signCount: credential.signCount,
        expected: Passkey.Expected(challenge: Passkey.challenge(of: client)!, origin: origin, rpID: "localhost"))
    checkEqual(count, .success(2), "browser assertion")
}

// 30. CBOR and HTTP from a stranger: refused, never a crash
struct Seeded {
    var state: UInt64 = 0x4B61_7261_6B6F_7321
    mutating func next(_ limit: Int) -> Int {
        state = state &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
        return Int((state >> 33) % UInt64(limit))
    }
    mutating func bytes(_ count: Int) -> Data { Data((0..<count).map { _ in UInt8(next(256)) }) }
}
do {
    let passkey = SoftPasskey()
    let challenge = ApprovalStore.secureRandom(32)
    let expected = Passkey.Expected(challenge: challenge, origin: "https://mac.example", rpID: "mac.example")
    let made = passkey.register(challenge, origin: "https://mac.example", rpID: "mac.example")
    let signed = passkey.assert(challenge, origin: "https://mac.example", rpID: "mac.example")
    check(CBOR.decode(made.attestation) != nil, "the whole object is read")

    var accepted = 0
    for length in 0..<made.attestation.count {
        if CBOR.decode(made.attestation.prefix(length)) != nil { accepted += 1 }
    }
    checkEqual(accepted, 0, "CBOR cut at every length")
    for length in 0..<signed.authData.count {
        let result = Passkey.verifyAssertion(
            clientDataJSON: signed.client, authenticatorData: Data(signed.authData.prefix(length)),
            signature: signed.signature, publicKey: passkey.key.publicKey.x963Representation,
            signCount: 0, expected: expected)
        if case .success = result { accepted += 1 }
    }
    checkEqual(accepted, 0, "authenticator data cut at every length")

    for wrong: [UInt8] in [[0x5A, 0xFF, 0xFF, 0xFF, 0xFF], [0x9B, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF],
                           [0xBA, 0x7F, 0xFF, 0xFF, 0xFF], [0x42, 0x00], [0x63, 0x61], [0x82, 0x00], [0xA1, 0x00],
                           [0x5F, 0xFF], [0xC0, 0x00], [0xFB, 0, 0, 0, 0, 0, 0, 0, 0], [0xA2, 0x01, 0x00, 0x01, 0x00],
                           [0x1C], [0x00, 0x00]] {
        check(CBOR.decode(Data(wrong)) == nil, "CBOR with a wrong length or kind: \(wrong)")
    }
    check(CBOR.decode(Data([0x81, 0x81, 0x81, 0x00])) != nil, "CBOR four deep")
    check(CBOR.decode(Data([0x81, 0x81, 0x81, 0x81, 0x00])) == nil, "CBOR five deep")
    check(CBOR.decode(Data(repeating: 0x81, count: 4000) + Data([0])) == nil, "CBOR very deep")
    check(CBOR.decode(Data([0x59, 0x10, 0x00]) + Data(count: 4096)) == nil, "CBOR over 4 kB")

    let request = Data("POST /api/add/start?x=1 HTTP/1.1\r\nHost: mac.example\r\nContent-Length: 4\r\n\r\nbody".utf8)
    var partial = 0
    for length in 0..<request.count where ApprovalHTTP.parse(Data(request.prefix(length))) == .incomplete { partial += 1 }
    checkEqual(partial, request.count, "HTTP cut at every length waits for more")

    var random = Seeded()
    var passed_through = 0
    for round in 0..<10_000 {
        // Half of them noise, half a good input with a few bytes changed.
        func input(_ good: Data) -> Data {
            if round % 2 == 0 { return random.bytes(random.next(300)) }
            var data = Data(good)
            for _ in 0..<(1 + random.next(4)) { data[random.next(data.count)] = UInt8(random.next(256)) }
            return data.prefix(random.next(data.count + 1) + data.count / 2)
        }
        _ = CBOR.decode(input(made.attestation))
        _ = ApprovalHTTP.parse(input(request))
        _ = Passkey.challenge(of: input(signed.client))
        _ = Passkey.verifyRegistration(clientDataJSON: made.client, attestationObject: input(made.attestation),
                                       expected: expected)
        if case .success = Passkey.verifyAssertion(
            clientDataJSON: signed.client, authenticatorData: signed.authData, signature: input(signed.signature),
            publicKey: passkey.key.publicKey.x963Representation, signCount: 0, expected: expected),
           round % 2 == 0 {
            passed_through += 1
        }
    }
    checkEqual(passed_through, 0, "10,000 random inputs: no noise passes as a signature")
}

// 31. the HTTP that is taken
do {
    func parse(_ text: String) -> HTTPParse { ApprovalHTTP.parse(Data(text.utf8)) }
    func refused(_ text: String, _ status: Int, _ what: String) {
        checkEqual(parse(text), .refused(status), "HTTP: \(what)")
    }
    checkEqual(parse("GET /api/folders?at=ab-_9 HTTP/1.1\r\nHost: mac.example\r\nCookie: a=b\r\n\r\n"),
               .request(HTTPRequest(method: "GET", path: "/api/folders", query: ["at": "ab-_9"],
                                    headers: ["host": "mac.example", "cookie": "a=b"])), "HTTP: a good request")
    refused("PUT / HTTP/1.1\r\n\r\n", 405, "another method")
    refused("GET / HTTP/2\r\n\r\n", 400, "another version")
    for target in ["/..", "/a/../b", "/a%2fb", "/a%2Fb", "/a%5Cb", "/a%00", "/a%2e%2e", "/a%0a", "/a%7f", "a", "/a\\b",
                   "http://mac.example/", "/a\u{7f}", "/a\u{1}"] {
        refused("GET \(target) HTTP/1.1\r\n\r\n", 400, "target \(target.debugDescription)")
    }
    refused("POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", 400, "Transfer-Encoding")
    refused("POST / HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\na", 400, "a second Content-Length")
    refused("POST / HTTP/1.1\r\nContent-Length: +1\r\n\r\na", 400, "a signed length")
    refused("POST / HTTP/1.1\r\nContent-Length: 16385\r\n\r\n", 413, "a body over 16 kB")
    refused("GET / HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n", 400, "a second Host")
    refused("GET / HTTP/1.1\r\nOrigin: a\r\nOrigin: b\r\n\r\n", 400, "a second Origin")
    refused("GET / HTTP/1.1\r\nA: b\r\n folded\r\n\r\n", 400, "a folded line")
    refused("GET / HTTP/1.1\r\nHost : a\r\n\r\n", 400, "a space before the colon")
    refused("GET / HTTP/1.1\nHost: a\r\n\r\n", 400, "a lone line feed")
    refused("GET / HTTP/1.1\r\nA: " + String(repeating: "a", count: 9000) + "\r\n\r\n", 431, "headers over 8 kB")
    refused("GET /" + String(repeating: "a", count: 9000), 431, "no end of the headers")
    let response = String(decoding: HTTPResponse(status: 404).serialized(), as: UTF8.self)
    checkEqual(response, "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\nContent-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nCache-Control: no-store\r\n\r\n",
               "the headers on every response")
}

// MARK: The service, with folders on this disk

/// The app's side of the page, with the gate that the app uses.
final class FakeFolders: FolderActions {
    let computerName = "Test Mac"
    let homeFolder: String
    let gate = AnswerGate()
    var requests: [FolderRequest] = []
    var shared: [SharedFolder] = []
    var blocked: Set<String> = []
    var slow: Set<String> = []
    var allowed: [(id: String, folder: ChosenFolder, level: FolderLevel)] = []
    var refusedIDs: [String] = []
    private let lock = NSLock()

    init(home: String) { homeFolder = home }

    func waitingRequests() -> [FolderRequest] { requests }
    func answerStatus() -> AnswerStatus? { gate.status }
    func answeredRequest(_ id: String) -> AnsweredRequest? { gate.answeredRequest(id) }
    func sharedFolders() -> [SharedFolder] { shared }
    func subfolders(of path: String) -> FolderRead {
        if slow.contains(path) { return .needsMac }
        return FolderBrowser.subfolders(of: path, home: homeFolder).map(FolderRead.folders) ?? .unreadable
    }
    func opensWithoutAsking(_ path: String) -> Bool { !slow.contains(path) }
    func refusal(ofSharing path: String) -> String? { blocked.contains(path) ? "Not this one." : nil }
    func allow(_ request: FolderRequest, folder: ChosenFolder, level: FolderLevel, by device: String) -> AnswerStart {
        let claim = gate.claim(AnsweredRequest(id: request.id, by: device, at: Date(), allowed: true, level: level))
        guard case .started = claim else { return claim }
        lock.lock()
        allowed.append((request.id, folder, level))
        lock.unlock()
        gate.settle(request.id)
        return .started
    }
    func refuse(_ request: FolderRequest, by device: String) -> AnswerStart {
        let claim = gate.claim(AnsweredRequest(id: request.id, by: device, at: Date(), allowed: false, level: request.level))
        guard case .started = claim else { return claim }
        lock.lock()
        refusedIDs.append(request.id)
        lock.unlock()
        gate.settle(request.id)
        return .started
    }
}

/// A service on a temporary home folder, with a clock that the test moves.
final class Bench {
    static let address = "https://mac.example"
    static let requestID = "0123456789", otherID = "abcdef0123"

    let box: String
    let home: String
    let store: ApprovalStore
    let folders: FakeFolders
    var now = Date(timeIntervalSince1970: 1_800_000_000)
    var events: [ApprovalEvent] = []
    var endedInvites = 0
    private(set) var service: ApprovalService!

    init() {
        let made = NSTemporaryDirectory() + "approve-" + UUID().uuidString
        for name in ["home/Documents", "home/Pictures", "outside"] {
            try! FileManager.default.createDirectory(atPath: made + "/" + name, withIntermediateDirectories: true)
        }
        box = ApprovalPaths.real(made)!
        home = box + "/home"
        store = try! ApprovalStore(url: URL(fileURLWithPath: box + "/approval.json"))
        try! store.setAddress(Self.address)
        folders = FakeFolders(home: home)
        folders.requests = [
            FolderRequest(id: Self.requestID, agent: "Hearth", folder: "Family photos", level: .look, reason: "A reason."),
            FolderRequest(id: Self.otherID, agent: "Ledger", folder: nil, level: .look, reason: "Another."),
        ]
        service = ApprovalService(
            store: store, actions: folders,
            page: ApprovalPage(html: Data("<p>page</p>".utf8), css: Data("css".utf8), script: Data("js".utf8)),
            clock: { [unowned self] in self.now }, onEvent: { [unowned self] in self.events.append($0) })
        service.inviteEnded = { [unowned self] in self.endedInvites += 1 }
    }

    deinit { try? FileManager.default.removeItem(atPath: box) }

    func send(_ method: String, _ path: String, _ body: [String: Any]? = nil, cookie: String? = nil,
              query: [String: String] = [:], host: String? = "mac.example", origin: String? = Bench.address,
              type: String? = "application/json") -> HTTPResponse {
        var headers: [String: String] = [:]
        headers["host"] = host
        if method == "POST" {
            headers["origin"] = origin
            headers["content-type"] = type
        }
        headers["cookie"] = cookie
        let data = body.map { try! JSONSerialization.data(withJSONObject: $0) } ?? Data("{}".utf8)
        return service.handle(HTTPRequest(method: method, path: path, query: query, headers: headers,
                                          body: method == "POST" ? data : Data()))
    }

    func object(_ response: HTTPResponse) -> [String: Any] {
        (try? JSONSerialization.jsonObject(with: response.body)) as? [String: Any] ?? [:]
    }

    var code: String {
        let url = service.newInvite()!
        return String(url.split(separator: "#")[1])
    }

    func challenge(_ response: HTTPResponse) -> Data {
        (object(response)["challenge"] as? String).flatMap(Base64URL.decode) ?? Data()
    }

    func finishAdd(_ passkey: SoftPasskey, challenge: Data, name: String = "Phone") -> HTTPResponse {
        let made = passkey.register(challenge, origin: Self.address, rpID: "mac.example")
        return send("POST", "/api/add/finish", ["clientDataJSON": b64(made.client),
                                                "attestationObject": b64(made.attestation), "name": name])
    }

    func add(_ passkey: SoftPasskey, name: String = "Phone") -> HTTPResponse {
        let start = send("POST", "/api/add/start", ["code": code])
        passkey.userHandle = store.userID
        return finishAdd(passkey, challenge: challenge(start), name: name)
    }

    func assertion(_ passkey: SoftPasskey, _ challenge: Data, _ forge: Forge = Forge()) -> [String: Any] {
        let made = passkey.assert(challenge, origin: Self.address, rpID: "mac.example", forge)
        return ["credentialId": b64(passkey.credentialID), "clientDataJSON": b64(made.client),
                "authenticatorData": b64(made.authData), "signature": b64(made.signature),
                "userHandle": b64(passkey.userHandle)]
    }

    func signIn(_ passkey: SoftPasskey) -> String? {
        let start = send("POST", "/api/session/start")
        let finish = send("POST", "/api/session/finish", assertion(passkey, challenge(start)))
        return finish.setCookie.map { String($0.prefix { $0 != ";" }) }
    }

    /// Adds a device and signs it in.
    func device() -> (passkey: SoftPasskey, cookie: String) {
        let passkey = SoftPasskey()
        check(add(passkey).status == 200, "bench: device added")
        return (passkey, signIn(passkey) ?? "")
    }

    func folder(_ path: [String], cookie: String) -> String {
        var listing = object(send("GET", "/api/folders", cookie: cookie))
        var token = ""
        for name in path {
            let entry = (listing["folders"] as? [[String: Any]])?.first { $0["name"] as? String == name }
            token = entry?["token"] as? String ?? "missing"
            listing = object(send("GET", "/api/folders", cookie: cookie, query: ["at": token]))
        }
        return token
    }

    func prepare(_ id: String, folder: String, level: String = "look", cookie: String) -> HTTPResponse {
        send("POST", "/api/requests/\(id)/prepare", ["folder": folder, "level": level], cookie: cookie)
    }

    func allow(_ id: String, _ passkey: SoftPasskey, _ challenge: Data, cookie: String) -> HTTPResponse {
        send("POST", "/api/requests/\(id)/allow", assertion(passkey, challenge), cookie: cookie)
    }

    func make(_ name: String) {
        try! FileManager.default.createDirectory(atPath: home + "/" + name, withIntermediateDirectories: true)
    }
}

// 32. adding a device: the invite
do {
    let bench = Bench()
    let url = bench.service.newInvite()!
    check(url.hasPrefix("https://mac.example/add#"), "the code is behind #")
    checkEqual(unb64(String(url.split(separator: "#")[1])).count, 32, "32 random bytes")

    let code = bench.code
    let start = bench.send("POST", "/api/add/start", ["code": code])
    checkEqual(start.status, 200, "the right code")
    let options = bench.object(start)
    checkEqual((options["rp"] as? [String: String])?["id"], "mac.example", "rp id")
    checkEqual((options["rp"] as? [String: String])?["name"], "Karakos", "rp name")
    checkEqual((options["pubKeyCredParams"] as? [[String: Any]])?.count, 1, "one algorithm")
    checkEqual((options["pubKeyCredParams"] as? [[String: Any]])?.first?["alg"] as? Int, -7, "ES256")
    checkEqual(options["attestation"] as? String, "none", "attestation none")
    let selection = options["authenticatorSelection"] as? [String: Any]
    checkEqual(selection?["residentKey"] as? String, "required", "resident key")
    checkEqual(selection?["userVerification"] as? String, "required", "user verification")
    checkEqual((options["excludeCredentials"] as? [Any])?.count, 0, "nothing to exclude yet")

    let passkey = SoftPasskey()
    let second = bench.send("POST", "/api/add/start", ["code": code])
    let added = bench.finishAdd(passkey, challenge: bench.challenge(start), name: "My\u{202E}\nphone" + String(repeating: "x", count: 80))
    checkEqual(added.status, 200, "the device is added")
    checkEqual(bench.store.devices.count, 1, "stored")
    checkEqual(bench.store.devices.first?.name.unicodeScalars.count, 40, "the name is at most 40 characters")
    check(bench.store.devices.first?.name.hasPrefix("My phone") == true, "the name is cleaned")
    checkEqual(bench.events, [.deviceAdded], "event: device added")
    check(!bench.service.inviteActive, "the invite ends")
    checkEqual(bench.send("POST", "/api/add/start", ["code": code]).status, 403, "one use: the code")
    checkEqual(bench.finishAdd(SoftPasskey(), challenge: bench.challenge(second)).status, 403,
               "one use: a challenge given out before")
    let again = bench.send("POST", "/api/add/start", ["code": bench.code])
    checkEqual((bench.object(again)["excludeCredentials"] as? [[String: String]])?.first?["id"],
               b64(passkey.credentialID), "present devices are excluded")
    checkEqual(bench.finishAdd(passkey, challenge: bench.challenge(again)).status, 403, "not registered twice")

    let late = bench.code
    let lateStart = bench.send("POST", "/api/add/start", ["code": late])
    bench.now += 10 * 60 - 1
    check(bench.service.inviteActive, "alive before 10 minutes")
    bench.now += 1
    checkEqual(bench.send("POST", "/api/add/start", ["code": late]).status, 403, "ends after 10 minutes")
    checkEqual(bench.finishAdd(SoftPasskey(), challenge: bench.challenge(lateStart)).status, 403,
               "nothing is added after it ended")

    let guessed = bench.code
    for _ in 0..<9 { _ = bench.send("POST", "/api/add/start", ["code": "wrong"]) }
    checkEqual(bench.endedInvites, 0, "nine wrong codes")
    checkEqual(bench.send("POST", "/api/add/start", ["code": guessed]).status, 200, "still the right code")
    _ = bench.send("POST", "/api/add/start", ["code": guessed + "x"])
    checkEqual(bench.endedInvites, 1, "the tenth wrong code ends it, and the window is told")
    checkEqual(bench.send("POST", "/api/add/start", ["code": guessed]).status, 403, "ended")

    let cancelled = bench.code
    let cancelledStart = bench.send("POST", "/api/add/start", ["code": cancelled])
    bench.service.cancelInvite()
    checkEqual(bench.send("POST", "/api/add/start", ["code": cancelled]).status, 403, "ends when cancelled")
    checkEqual(bench.finishAdd(SoftPasskey(), challenge: bench.challenge(cancelledStart)).status, 403,
               "cancelled before the finish")
    let replaced = bench.code
    _ = bench.code
    checkEqual(bench.send("POST", "/api/add/start", ["code": replaced]).status, 403, "one invite at a time")
    checkEqual(bench.store.devices.count, 1, "none of these added a device")

    for _ in 0..<9 { _ = bench.add(SoftPasskey()) }
    checkEqual(bench.store.devices.count, 10, "ten devices")
    let eleventh = bench.add(SoftPasskey())
    checkEqual(eleventh.status, 409, "at most 10")
    checkEqual(bench.store.devices.count, 10, "still ten")
}

// 33. signing in: challenges, counter, session
do {
    let bench = Bench()
    let (passkey, cookie) = bench.device()
    check(cookie.hasPrefix("__Host-karakos-approve="), "the cookie")
    func finish(_ values: [String: Any]) -> HTTPResponse { bench.send("POST", "/api/session/finish", values) }
    func challenge() -> Data { bench.challenge(bench.send("POST", "/api/session/start")) }

    let options = bench.object(bench.send("POST", "/api/session/start"))
    checkEqual((options["allowCredentials"] as? [Any])?.count, 0, "no list of credentials for a stranger")
    let good = finish(bench.assertion(passkey, challenge()))
    checkEqual(good.status, 200, "signed in")
    check(good.setCookie?.hasSuffix("; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=900") == true,
          "cookie attributes")

    let used = challenge()
    checkEqual(finish(bench.assertion(passkey, used)).status, 200, "first use")
    checkEqual(finish(bench.assertion(passkey, used)).status, 403, "a used challenge")
    let failed = challenge()
    checkEqual(finish(bench.assertion(passkey, failed, Forge(origin: "https://evil.example"))).status, 403, "failed")
    checkEqual(finish(bench.assertion(passkey, failed)).status, 403, "a failed check uses it up")
    bench.events = []
    let addChallenge = bench.challenge(bench.send("POST", "/api/add/start", ["code": bench.code]))
    checkEqual(finish(bench.assertion(passkey, addChallenge)).status, 403, "a challenge of another purpose")
    checkEqual(bench.events, [.wrongPasskey], "event: wrong passkey")
    let old = challenge()
    bench.now += 2 * 60
    checkEqual(finish(bench.assertion(passkey, old)).status, 403, "after 2 minutes")
    checkEqual(finish(bench.assertion(passkey, challenge(), Forge(count: 1))).status, 403, "a counter that goes back")
    checkEqual(finish(bench.assertion(SoftPasskey(), challenge())).status, 403, "an unknown passkey")
    var nobody = bench.assertion(passkey, challenge())
    nobody["userHandle"] = nil
    checkEqual(finish(nobody).status, 403, "no user handle")
    checkEqual(bench.send("GET", "/api/requests", cookie: cookie).status, 200, "a session outlives a challenge")

    let fresh = bench.signIn(passkey)!
    bench.now += 15 * 60 - 1
    checkEqual(bench.send("GET", "/api/requests", cookie: fresh).status, 200, "alive before 15 minutes")
    bench.now += 1
    checkEqual(bench.send("GET", "/api/requests", cookie: fresh).status, 401, "ends after 15 minutes")

    let sessions = (0..<21).map { _ -> String in
        bench.now += 1
        return bench.signIn(passkey)!
    }
    checkEqual(sessions.filter { bench.send("GET", "/api/requests", cookie: $0).status == 200 }.count, 20,
               "at most 20 sessions")
    checkEqual(bench.send("GET", "/api/requests", cookie: sessions[0]).status, 401, "the oldest went")
    try! bench.store.remove(id: bench.store.devices[0].id)
    checkEqual(bench.send("GET", "/api/requests", cookie: sessions[20]).status, 401,
               "removing a device ends its sessions")
}

// 34. without a session every route answers the same; Host and Origin
do {
    let bench = Bench()
    let (passkey, cookie) = bench.device()
    let routes: [(String, String)] = [
        ("GET", "/api/requests"), ("GET", "/api/folders"),
        ("POST", "/api/requests/\(Bench.requestID)/prepare"), ("POST", "/api/requests/\(Bench.requestID)/allow"),
        ("POST", "/api/requests/\(Bench.requestID)/refuse"), ("POST", "/api/requests/ffffffffff/refuse"),
        ("POST", "/api/requests/x/allow"),
    ]
    func ask(_ cookie: String?) -> [Data] {
        routes.map { bench.send($0.0, $0.1, cookie: cookie).serialized() }
    }
    let waiting = ask(nil)
    let forged = ask("__Host-karakos-approve=" + b64(ApprovalStore.secureRandom(32)))
    let kept = bench.folders.requests
    bench.folders.requests = []
    let empty = ask(nil)
    bench.folders.requests = kept
    let unauthorized = HTTPResponse(status: 401).serialized()
    checkEqual(waiting, Array(repeating: unauthorized, count: routes.count), "401 with an empty body")
    checkEqual(empty, waiting, "the same bytes whether a request waits or not")
    checkEqual(forged, waiting, "a made-up cookie")
    checkEqual(bench.folders.refusedIDs.count + bench.folders.allowed.count, 0, "nothing was answered")

    let page = bench.send("GET", "/")
    bench.folders.requests = []
    checkEqual(bench.send("GET", "/"), page, "the page is the same with no request")
    checkEqual(bench.send("GET", "/add"), page, "and behind /add")
    bench.folders.requests = kept
    checkEqual(bench.send("GET", "/approve.js").body, Data("js".utf8), "script")
    checkEqual(bench.send("GET", "/nothing"), HTTPResponse(status: 404), "an unknown path says nothing")
    checkEqual(bench.send("GET", "/nothing", cookie: cookie), HTTPResponse(status: 404), "also with a session")

    for host in [nil, "evil.example", "127.0.0.1:18796", "localhost", "mac.example:8443", "mac.example.evil.example"] {
        for path in ["/", "/api/requests"] {
            checkEqual(bench.send("GET", path, cookie: cookie, host: host).status, 403, "Host \(host ?? "none") \(path)")
        }
    }
    checkEqual(bench.send("GET", "/", host: "MAC.example:443").status, 200, "the same host written otherwise")
    let refuse = "/api/requests/\(Bench.requestID)/refuse"
    for origin in [nil, "null", "https://evil.example", "http://mac.example", "https://mac.example/"] {
        checkEqual(bench.send("POST", refuse, cookie: cookie, origin: origin).status, 403, "Origin \(origin ?? "none")")
        checkEqual(bench.send("POST", "/api/session/start", origin: origin).status, 403, "Origin on sign-in")
    }
    for type in [nil, "text/plain", "application/x-www-form-urlencoded", "application/json; charset=utf-8"] {
        checkEqual(bench.send("POST", refuse, cookie: cookie, type: type).status, 403, "Content-Type \(type ?? "none")")
    }
    checkEqual(bench.folders.refusedIDs.count, 0, "nothing was answered by these")

    let nonce = ApprovalStore.secureRandom(32)
    let proof = bench.send("GET", "/.well-known/karakos-approve", query: ["n": b64(nonce)], host: "127.0.0.1:18796")
    checkEqual(proof.status, 200, "the check route answers for any Host")
    checkEqual(bench.object(proof)["proof"] as? String,
               b64(ApprovalService.checkProof(key: bench.store.checkKey, nonce: nonce)), "the proof")
    checkEqual(bench.object(proof).count, 1, "and nothing else")
    checkEqual(bench.send("GET", "/.well-known/karakos-approve", query: ["n": "short"]).status, 404, "a short nonce")

    let other = bench.signIn(passkey)!
    let token = bench.folder(["Documents"], cookie: cookie)
    checkEqual(bench.send("GET", "/api/folders", cookie: cookie, query: ["at": token]).status, 200, "own token")
    checkEqual(bench.send("GET", "/api/folders", cookie: other, query: ["at": token]).status, 404,
               "a folder token of another session")
    checkEqual(bench.prepare(Bench.requestID, folder: token, cookie: other).status, 404,
               "and it prepares nothing there")
    checkEqual(bench.send("GET", "/api/folders", cookie: cookie, query: ["at": bench.home]).status, 404,
               "a path is not a token")
    let answer = bench.send("POST", refuse, cookie: cookie)
    checkEqual(answer.status, 200, "with all in order, one press refuses")
    checkEqual(bench.folders.refusedIDs, [Bench.requestID], "refused")
    checkEqual(bench.events.last, .refused, "event: refused")
    let second = bench.send("POST", refuse, cookie: other)
    checkEqual(second.status, 409, "answered already")
    checkEqual(bench.object(second)["by"] as? String, "Phone", "who answered")
    checkEqual(bench.object(second)["allowed"] as? Bool, false, "what was answered")
    check(bench.object(second)["at"] != nil, "and when")
}

// 35. browsing
do {
    let bench = Bench()
    let (_, cookie) = bench.device()
    for name in [".ssh", "Thing.app", "Photos.photoslibrary", "Documents/Recipes", "Documents/Blocked"] {
        bench.make(name)
    }
    _ = FileManager.default.createFile(atPath: bench.home + "/a file", contents: Data())
    let files = FileManager.default
    try! files.createSymbolicLink(atPath: bench.home + "/Away", withDestinationPath: bench.box + "/outside")
    try! files.createSymbolicLink(atPath: bench.home + "/Keys", withDestinationPath: bench.home + "/.ssh")
    try! files.createSymbolicLink(atPath: bench.home + "/Program", withDestinationPath: bench.home + "/Thing.app")
    try! files.createSymbolicLink(atPath: bench.home + "/Myself", withDestinationPath: bench.home)
    try! files.createSymbolicLink(atPath: bench.home + "/Shortcut", withDestinationPath: bench.home + "/Documents/Recipes")
    bench.folders.shared = [SharedFolder(id: "0a1b2c3d", level: .look, name: "Recipes",
                                         path: bench.home + "/Documents/Recipes", mount: "Recipes",
                                         since: "2026-01-05", state: "ok")]
    let listing = bench.object(bench.send("GET", "/api/folders", cookie: cookie))
    let names = (listing["folders"] as? [[String: Any]])?.compactMap { $0["name"] as? String }
    checkEqual(names, ["Documents", "Pictures"], "no hidden folders, packages, files or links, also not one that stays inside")
    checkEqual((listing["here"] as? [String: Any])?["home"] as? Bool, true, "starts at the home folder")
    let documents = bench.object(bench.send("GET", "/api/folders", cookie: cookie,
                                            query: ["at": bench.folder(["Documents"], cookie: cookie)]))
    checkEqual((documents["folders"] as? [[String: Any]])?.last?["shared"] as? String, "look", "already shared")
    check(!String(decoding: bench.send("GET", "/api/folders", cookie: cookie).body, as: UTF8.self)
        .contains(bench.box), "no path is sent")

    let homeToken = (listing["here"] as! [String: Any])["token"] as! String
    checkEqual(bench.prepare(Bench.requestID, folder: homeToken, cookie: cookie).status, 422,
               "the home folder is not chosen")
    bench.folders.blocked = [bench.home + "/Documents/Blocked"]
    let blocked = bench.prepare(Bench.requestID, folder: bench.folder(["Documents", "Blocked"], cookie: cookie),
                                cookie: cookie)
    checkEqual(bench.object(blocked)["text"] as? String, "Not this one.", "folders check refuses")
    let recipes = bench.prepare(Bench.requestID, folder: bench.folder(["Documents", "Recipes"], cookie: cookie), cookie: cookie)
    checkEqual(bench.object(recipes)["restarts"] as? Bool, false, "shared already: nothing restarts")
    let pictures = bench.folder(["Pictures"], cookie: cookie)
    bench.folders.slow = [bench.home + "/Pictures"]
    checkEqual(bench.object(bench.send("GET", "/api/folders", cookie: cookie, query: ["at": pictures]))["error"] as? String,
               "needs_mac", "macOS asks at the Mac")
    checkEqual(bench.object(bench.prepare(Bench.requestID, folder: pictures, cookie: cookie))["error"] as? String,
               "needs_mac", "and nothing is prepared for it")

    for index in 0..<503 { bench.make("Many/\(index)") }
    checkEqual(FolderBrowser.subfolders(of: bench.home + "/Many", home: bench.home)?.count, 500, "at most 500")
    checkEqual(FolderBrowser.subfolders(of: bench.home + "/Many", home: bench.home)?.map(\.name).prefix(3).joined(separator: " "),
               "0 1 2", "sorted")

    // A read that hangs: no answer in time, and no second read beside it.
    let reader = BoundedReader<Int>(limit: 0.2)
    let release = DispatchSemaphore(value: 0)
    let counter = NSLock()
    var reads = 0
    let hang: () -> Int = {
        counter.lock()
        reads += 1
        counter.unlock()
        release.wait()
        return 1
    }
    check(reader.read("a", hang) == nil, "a hanging read ends for the caller")
    check(reader.read("a", hang) == nil, "asked again")
    checkEqual(reads, 1, "never a second read of a folder while one hangs")
    checkEqual(reader.read("b", { 2 }), 2, "another folder is read")
    release.signal()
    Thread.sleep(forTimeInterval: 0.3)
    checkEqual(reader.read("a", { 3 }), 3, "read again once the first ended")
}

// 36. a signature names one request, one folder and one level
do {
    let bench = Bench()
    let (passkey, cookie) = bench.device()
    bench.make("Documents/One")
    bench.make("Documents/Two")
    let one = bench.folder(["Documents", "One"], cookie: cookie)
    let two = bench.folder(["Documents", "Two"], cookie: cookie)

    let forOne = bench.challenge(bench.prepare(Bench.requestID, folder: one, cookie: cookie))
    let forTwo = bench.challenge(bench.prepare(Bench.requestID, folder: two, cookie: cookie))
    let wider = bench.challenge(bench.prepare(Bench.requestID, folder: one, level: "change", cookie: cookie))
    checkEqual(Set([forOne, forTwo, wider]).count, 3, "each choice has its own challenge")

    checkEqual(bench.allow(Bench.otherID, passkey, forOne, cookie: cookie).status, 403,
               "an assertion for one request does not allow another")
    checkEqual(bench.allow(Bench.requestID, passkey, forOne, cookie: cookie).status, 403, "and it is used up")
    let start = bench.challenge(bench.send("POST", "/api/session/start"))
    checkEqual(bench.allow(Bench.requestID, passkey, start, cookie: cookie).status, 403, "a sign-in allows nothing")
    let elsewhere = bench.signIn(passkey)!
    let mine = bench.challenge(bench.prepare(Bench.requestID, folder: one, cookie: cookie))
    checkEqual(bench.allow(Bench.requestID, passkey, mine, cookie: elsewhere).status, 403, "of another session")
    let (second, secondCookie) = bench.device()
    let theirs = bench.challenge(bench.prepare(Bench.requestID, folder: one, cookie: cookie))
    checkEqual(bench.allow(Bench.requestID, second, theirs, cookie: cookie).status, 403, "of another device")
    let madeUp = bench.allow(Bench.requestID, second, Data(SHA256.hash(data: Data("x".utf8))), cookie: secondCookie)
    checkEqual(madeUp.status, 403, "a challenge that was never given out")
    checkEqual(bench.folders.allowed.count, 0, "nothing was allowed")

    // The assertion decides the folder and the level, whatever else is sent.
    var values = bench.assertion(passkey, forTwo)
    values["folder"] = one
    values["level"] = "change"
    checkEqual(bench.send("POST", "/api/requests/\(Bench.requestID)/allow", values, cookie: cookie).status, 200, "allowed")
    checkEqual(bench.folders.allowed.map(\.folder.path), [bench.home + "/Documents/Two"], "the folder that was signed")
    checkEqual(bench.folders.allowed.map(\.level), [.look], "the level that was signed")
    checkEqual(bench.events.last, .allowed, "event: allowed")
    let late = bench.allow(Bench.requestID, passkey, wider, cookie: cookie)
    checkEqual(late.status, 409, "the request is answered")

    let swapped = bench.challenge(bench.prepare(Bench.otherID, folder: one, cookie: cookie))
    try! FileManager.default.removeItem(atPath: bench.home + "/Documents/One")
    try! FileManager.default.createSymbolicLink(atPath: bench.home + "/Documents/One",
                                                withDestinationPath: bench.box + "/outside")
    let linked = bench.allow(Bench.otherID, passkey, swapped, cookie: cookie)
    checkEqual(linked.status, 409, "a folder that became a link is refused")
    checkEqual(bench.object(linked)["error"] as? String, "changed", "and says so")
    try! FileManager.default.removeItem(atPath: bench.home + "/Documents/One")
    try! FileManager.default.createSymbolicLink(atPath: bench.home + "/Documents/One",
                                                withDestinationPath: bench.home + "/Documents/Two")
    checkEqual(bench.prepare(Bench.otherID, folder: one, cookie: cookie).status, 409, "also inside the home folder")
    checkEqual(bench.folders.allowed.count, 1, "only the first answer")

    bench.folders.requests = []
    let gone = bench.send("POST", "/api/requests/\(Bench.otherID)/refuse", cookie: cookie)
    checkEqual(gone.status, 409, "a request that no longer waits")
}

// 37. two answers at the same moment: exactly one wins
do {
    var wins = Set<Int>()
    for round in 0..<200 {
        let gate = AnswerGate()
        let lock = NSLock()
        var started = 0
        DispatchQueue.concurrentPerform(iterations: 8) { index in
            let answer = AnsweredRequest(id: "0123456789", by: index == 0 ? nil : "Phone", at: Date(),
                                         allowed: index % 2 == 0, level: .look)
            guard case .started = gate.claim(answer) else { return }
            lock.lock()
            started += 1
            lock.unlock()
            if round % 2 == 0 { gate.settle(answer.id) }
        }
        wins.insert(started)
    }
    checkEqual(wins, [1], "one claim of eight")

    let gate = AnswerGate()
    let mac = AnsweredRequest(id: "0123456789", by: nil, at: Date(), allowed: true, level: .look)
    let phone = AnsweredRequest(id: "0123456789", by: "Phone", at: Date(), allowed: false, level: .look)
    checkEqual(gate.claim(mac), .started, "the Mac claims")
    checkEqual(gate.claim(phone), .conflict(mac), "who is answering")
    checkEqual(gate.claim(AnsweredRequest(id: "abcdef0123", by: "Phone", at: Date(), allowed: true, level: .look)),
               .conflict(nil), "no other answer runs beside it")
    gate.release(mac.id)
    checkEqual(gate.claim(phone), .started, "free again after a claim that changed nothing")
    gate.settle(phone.id)
    checkEqual(gate.claim(mac), .conflict(phone), "answered for good")
    check(!gate.busy, "and no claim is left")

    // Through the service, against the button of the app.
    for _ in 0..<25 {
        let bench = Bench()
        let (_, cookie) = bench.device()
        let request = bench.folders.requests[0]
        var macWon = false
        var status = 0
        DispatchQueue.concurrentPerform(iterations: 2) { side in
            if side == 0 {
                status = bench.send("POST", "/api/requests/\(request.id)/refuse", cookie: cookie).status
            } else {
                let claim = bench.folders.gate.claim(mac)
                macWon = claim == .started
                if macWon { bench.folders.gate.settle(mac.id) }
            }
        }
        check(macWon != (status == 200), "the Mac or the phone, not both and not neither: \(macWon) \(status)")
    }
}

// 38. the store
do {
    let box = NSTemporaryDirectory() + "approve-store-" + UUID().uuidString
    defer { try? FileManager.default.removeItem(atPath: box) }
    let url = URL(fileURLWithPath: box + "/approval.json")
    let store = try! ApprovalStore(url: url)
    check(store.address == nil && store.devices.isEmpty, "no file: empty")
    try! store.setAddress("HTTPS://Mac.Example:443/")
    checkEqual(store.address, "https://mac.example", "the address is normalized")
    checkEqual((try? FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? NSNumber)?.intValue,
               0o600, "mode 0600")
    for bad in ["http://mac.example", "https://mac.example/path", "https://mac.example?a", "https://user@mac.example",
                "https://192.0.2.1", "https://[::1]", "https://", "https://mac.example:0", "https://-a.example",
                "https://a..example", "mac.example"] {
        check(ApprovalStore.normalizedAddress(bad) == nil, "not an address: \(bad)")
    }
    checkEqual(ApprovalStore.normalizedAddress("https://mac.example:8443"), "https://mac.example:8443", "with a port")
    checkEqual(ApprovalStore.host(of: "https://mac.example:8443"), "mac.example", "the relying party has no port")
    try! store.setPort(18797)
    let device = ApprovalDevice(id: "one", credentialID: Data([1]), publicKey: Data([4]), name: "Phone",
                                added: Date(timeIntervalSince1970: 1_800_000_000))
    try! store.add(device)
    let read = try! ApprovalStore(url: url)
    checkEqual(read.devices, [device], "read back")
    checkEqual(read.port, 18797, "port")
    checkEqual(read.checkKey, store.checkKey, "the check key stays")
    checkEqual(read.checkKey.count, 32, "32 bytes")
    checkEqual(read.userID, store.userID, "one user id for this Mac")
    let text = String(decoding: try! Data(contentsOf: url), as: UTF8.self)
    for field in ["address", "port", "check_key", "devices", "credential_id", "public_key", "name", "added", "sign_count"] {
        check(text.contains("\"\(field)\""), "field \(field)")
    }
    checkEqual(try! read.used(id: "one", signCount: 5, at: Date()), true, "counter 5")
    checkEqual(try! read.used(id: "one", signCount: 5, at: Date()), false, "the same counter twice")

    check(!read.wouldRemoveDevices(address: "https://mac.example:8443"), "another port keeps devices")
    check(read.wouldRemoveDevices(address: "https://other.example"), "another host would remove them")
    try! read.setAddress("https://mac.example:8443")
    checkEqual(read.devices.count, 1, "kept")
    try! read.setAddress("https://other.example")
    checkEqual(read.devices.count, 0, "another host removes all devices")
    checkEqual(try! ApprovalStore(url: url).devices.count, 0, "in the file too")

    let damaged = ApprovalStore.damagedURL(for: url)
    checkEqual(damaged.lastPathComponent, "approval.json.damaged", "name of the copy")
    for content in ["", "{", "[]", #"{"devices":[]}"#, #"{"check_key":"AAAA","devices":[]}"#] {
        try! Data(content.utf8).write(to: url)
        for attempt in 1...2 {
            var thrown: Error?
            do { _ = try ApprovalStore(url: url) } catch { thrown = error }
            checkEqual(thrown as? ApprovalStoreFailure, .damaged, "damaged store, try \(attempt): \(content)")
        }
        checkEqual(try? String(contentsOf: damaged, encoding: .utf8), content, "kept beside it")
        checkEqual(try? String(contentsOf: url, encoding: .utf8), content, "and never replaced by an empty one")
    }

    checkEqual(KarakosLogic.folderPlacesArguments(paths: ["/a", "/b"]), ["folders", "places", "/a", "/b"], "places args")
    checkEqual(KarakosLogic.parseFolderPlaces("1\n0\n", count: 2), [true, false], "places")
    check(KarakosLogic.parseFolderPlaces("1\n", count: 2) == nil, "an answer that is too short")
    check(KarakosLogic.parseFolderPlaces("1\nyes\n", count: 2) == nil, "an answer that is not one")
}

// MARK: - Setting up approval from another device

// 40. the address field
do {
    func read(_ text: String) -> AddressInput { KarakosLogic.readAddressField(text) }
    let good: [(String, String)] = [
        ("approve.example", "https://approve.example"),
        ("https://approve.example", "https://approve.example"),
        ("  HTTPS://Approve.Example/ \n", "https://approve.example"),
        ("approve.example:443", "https://approve.example"),
        ("https://approve.example:8443", "https://approve.example:8443"),
        ("mac-mini.tail0000.example", "https://mac-mini.tail0000.example"),
    ]
    for (typed, address) in good {
        checkEqual(read(typed), .address(address), "taken: \(typed)")
    }
    let bad: [(String, AddressProblem)] = [
        ("http://approve.example", .http),
        ("HTTP://approve.example", .http),
        ("approve.example/approve", .path),
        ("https://approve.example/add#x", .path),
        ("approve.example?a=1", .path),
        ("approve.example#top", .path),
        ("approve.example//", .path),
        ("maya@approve.example", .userName),
        ("https://maya:secret@approve.example", .userName),
        ("192.0.2.1", .ipAddress),
        ("https://203.0.113.7:8443", .ipAddress),
        ("[2001:db8::1]", .ipAddress),
        ("https://[2001:db8::1]:443", .ipAddress),
        ("2001:db8::1", .ipAddress),
        ("ftp://approve.example", .invalid),
        ("approve .example", .invalid),
        ("approve.example:0", .invalid),
        ("approve.example:99999", .invalid),
        ("-approve.example", .invalid),
        ("approve..example", .invalid),
        ("https://", .invalid),
        ("javascript:alert(1)", .invalid),
    ]
    for (typed, problem) in bad {
        checkEqual(read(typed), .problem(problem), "refused: \(typed)")
    }
    checkEqual(read("   "), .empty, "nothing typed")
    checkEqual(Set(AddressProblem.allCases.map(\.sentence)).count, AddressProblem.allCases.count,
               "one sentence for each")
    for problem in AddressProblem.allCases {
        check(problem.sentence.hasSuffix("."), "a sentence: \(problem.sentence)")
    }
}

// 41. the check of an address: four results
do {
    let key = Data(repeating: 7, count: 32)
    let nonce = Data(repeating: 9, count: 32)
    func body(_ proof: Data) -> Data { Data("{\"proof\":\"\(b64(proof))\"}".utf8) }
    let right = body(ApprovalService.checkProof(key: key, nonce: nonce))
    func result(_ status: Int?, _ body: Data? = nil, error: Int? = nil) -> AddressCheck {
        KarakosLogic.addressCheck(status: status, body: body, error: error, key: key, nonce: nonce)
    }
    checkEqual(result(200, right), .reaches, "the right proof")
    checkEqual(result(200, body(ApprovalService.checkProof(key: Data(repeating: 8, count: 32), nonce: nonce))),
               .elsewhere, "a wrong HMAC: another key")
    checkEqual(result(200, body(ApprovalService.checkProof(key: key, nonce: Data(repeating: 1, count: 32)))),
               .elsewhere, "a wrong HMAC: another nonce")
    checkEqual(result(200, body(Data(HMAC<SHA256>.authenticationCode(for: Data("x".utf8), using: SymmetricKey(data: key))))),
               .elsewhere, "a wrong HMAC: another message")
    checkEqual(result(200, Data("<html>router</html>".utf8)), .elsewhere, "another program")
    checkEqual(result(200, Data("{\"proof\":4}".utf8)), .elsewhere, "no text")
    checkEqual(result(404, right), .elsewhere, "not found")
    checkEqual(result(301), .elsewhere, "a redirect is not followed")
    for status in [502, 503, 504] {
        checkEqual(result(status), .noAnswer, "nothing behind the proxy (\(status))")
    }
    for code in [-1001, -1003, -1004, -1005, -1009] {
        checkEqual(result(nil, error: code), .noAnswer, "no answer (\(code))")
    }
    for code in [-1200, -1201, -1202, -1203, -1204, -1205, -1206, -1022] {
        checkEqual(result(nil, error: code), .noHTTPS, "HTTPS does not work (\(code))")
    }
    checkEqual(result(nil, error: -1017), .elsewhere, "not HTTP")
    checkEqual(AddressCheck.allCases.map(\.sentence),
               ["The address reaches this Mac, and HTTPS works", "The address does not answer",
                "HTTPS does not work at this address", "The address leads to another computer or program"],
               "the four sentences")
    checkEqual(KarakosLogic.checkURL(address: "https://approve.example", nonce: nonce)?.absoluteString,
               "https://approve.example/.well-known/karakos-approve?n=" + b64(nonce), "the address of the check")
}

// 42. "Continue" is off until the address that stands there reached this Mac
do {
    var form = ApprovalForm()
    check(!form.canCheck && !form.canContinue, "an empty field")
    form.edit("approve.example")
    check(form.canCheck && !form.canContinue, "not checked yet")
    guard let run = form.startCheck() else { fatalError("no check") }
    checkEqual(run.address, "https://approve.example", "the address that is checked")
    check(!form.canCheck && !form.canContinue, "while it checks")
    for result in AddressCheck.allCases {
        var other = form
        other.finishCheck(result, of: run.address, run: run.run)
        checkEqual(other.canContinue, result == .reaches, "Continue after \(result)")
        check(other.canCheck, "Check again after \(result)")
        other.edit("approve.example2")
        check(!other.canContinue && other.state == .none && other.checked == nil, "an edit takes the result away")
    }
    var late = form
    late.edit("other.example")
    _ = late.startCheck()
    late.finishCheck(.reaches, of: run.address, run: run.run)
    check(!late.canContinue, "a late result of another address is ignored")
    var reopened = ApprovalForm()
    reopened.edit("other.example")
    _ = reopened.startCheck()
    reopened.finishCheck(.reaches, of: run.address, run: run.run)
    check(!reopened.canContinue, "also in a window that was opened again")
    form.edit("http://approve.example")
    check(form.startCheck() == nil, "nothing to check")
    checkEqual(form.state, .problem(.http), "the sentence is shown")
}

// 43. which window the menu item opens, and when the server listens
do {
    let cases: [(Bool, Int, Bool, AppState)] = [
        (false, 0, false, .phone),
        (true, 0, false, .qr),
        (true, 1, false, .devices),
        (true, 10, false, .devices),
        (true, 0, true, .devices),
        (true, 2, true, .devices),
        (false, 0, true, .phone),
    ]
    for (address, devices, failed, window) in cases {
        checkEqual(KarakosLogic.approvalWindow(hasAddress: address, devices: devices, portFailed: failed), window,
                   "address \(address), \(devices) devices, port failed \(failed)")
    }
    func wanted(_ kind: InstallKind, _ machine: String, _ address: Bool, _ setting: Bool) -> Bool {
        KarakosLogic.approvalServerWanted(kind: kind, machine: machine, hasAddress: address, settingUp: setting)
    }
    check(wanted(.vm, "running", true, false), "an address: it listens")
    check(wanted(.vm, "stopped", true, false), "also while the machine is stopped")
    check(wanted(.vm, "running", false, true), "while an address is set up")
    check(!wanted(.vm, "running", false, false), "no address: nothing listens")
    check(!wanted(.local, "running", true, true), "never with Local Install")
    check(!wanted(.vm, "absent", true, true), "never without a machine")

    checkEqual(KarakosLogic.cardAddress("https://approve.example", devices: 1), "https://approve.example", "a link")
    check(KarakosLogic.cardAddress("https://approve.example", devices: 0) == nil, "no device, no link")
    check(KarakosLogic.cardAddress(nil, devices: 3) == nil, "no address, no link")
    checkEqual(KarakosLogic.folderApproveAddressArguments("https://approve.example"),
               ["folders", "approve-address", "https://approve.example"], "the address for the machine")
    checkEqual(KarakosLogic.folderApproveAddressArguments(nil), ["folders", "approve-address", "none"], "or none")
    checkEqual(Copy.changeAddressBody(1), "A passkey works only for its own address. Changing it removes 1 device.", "one")
    checkEqual(Copy.changeAddressBody(2), "A passkey works only for its own address. Changing it removes 2 devices.", "two")
    checkEqual(DeviceRow(id: "1", name: "Phone", added: "Jan 5, 2026").detail, "Added Jan 5, 2026 · Not used yet", "new")
    checkEqual(DeviceRow(id: "1", name: "Phone", added: "Jan 5, 2026", used: "yesterday").detail,
               "Added Jan 5, 2026 · Last used yesterday", "used")
    var full = ApprovalForm()
    full.devices = (1...10).map { DeviceRow(id: String($0), name: "Phone", added: "today") }
    check(!full.canAddDevice, "no eleventh device")
    full.devices.removeLast()
    check(full.canAddDevice, "room again")
    full.portFailed = true
    check(!full.canAddDevice, "no port, no code")
}

#if canImport(CoreImage)
// 44. the QR code
do {
    let link = "https://approve.example/add#" + String(repeating: "Ab3dEf7hIj9", count: 4)
    guard let modules = QRCode.modules(for: link) else { fatalError("no code") }
    let count = modules.count
    check(count >= 21 && (count - 21) % 4 == 0 && modules.allSatisfy { $0.count == count }, "a square symbol (\(count))")
    // A finder pattern: a dark ring, a light ring, a dark middle of 3 by 3.
    func finder(_ top: Int, _ left: Int) -> Bool {
        (0..<7).allSatisfy { row in
            (0..<7).allSatisfy { column in
                let ring = max(abs(row - 3), abs(column - 3))
                return modules[top + row][left + column] == (ring != 2)
            }
        }
    }
    check(finder(0, 0) && finder(0, count - 7) && finder(count - 7, 0), "finder patterns where a camera looks for them")
    check(!finder(count - 7, count - 7), "not mirrored")

    // The picture of it reads back as the link.
    let cell = 6, margin = 4, side = (count + 2 * margin) * cell
    var pixels = [UInt8](repeating: 255, count: side * side)
    for y in 0..<(count * cell) {
        for x in 0..<(count * cell) where modules[y / cell][x / cell] {
            pixels[(y + margin * cell) * side + x + margin * cell] = 0
        }
    }
    let image = CIImage(bitmapData: Data(pixels), bytesPerRow: side, size: CGSize(width: side, height: side),
                        format: .L8, colorSpace: CGColorSpaceCreateDeviceGray())
    let detector = CIDetector(ofType: CIDetectorTypeQRCode, context: nil,
                              options: [CIDetectorAccuracy: CIDetectorAccuracyHigh])
    let found = detector?.features(in: image).compactMap { ($0 as? CIQRCodeFeature)?.messageString }
    checkEqual(found ?? [], [link], "the code holds the link")
}
#endif

#if canImport(Network)
// 39. the listener and its limits
do {
    func dial(_ port: UInt16) -> Int32 {
        let descriptor = socket(AF_INET, SOCK_STREAM, 0)
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = port.bigEndian
        address.sin_addr.s_addr = inet_addr("127.0.0.1")
        var wait = timeval(tv_sec: 8, tv_usec: 0)
        setsockopt(descriptor, SOL_SOCKET, SO_RCVTIMEO, &wait, socklen_t(MemoryLayout<timeval>.size))
        var one: Int32 = 1
        setsockopt(descriptor, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
        _ = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(descriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return descriptor
    }
    func say(_ descriptor: Int32, _ text: String) {
        _ = text.withCString { write(descriptor, $0, strlen($0)) }
    }
    func hear(_ descriptor: Int32) -> String {
        var out = Data()
        var chunk = [UInt8](repeating: 0, count: 4096)
        while true {
            let count = read(descriptor, &chunk, chunk.count)
            if count <= 0 { break }
            out.append(contentsOf: chunk[0..<count])
        }
        close(descriptor)
        return String(decoding: out, as: UTF8.self)
    }
    func ask(_ port: UInt16, _ text: String) -> String {
        let descriptor = dial(port)
        say(descriptor, text)
        return hear(descriptor)
    }

    let bench = Bench()
    let page = ApprovalPage(html: Data("<p>page</p>".utf8), css: Data(), script: Data())
    var limits = ApprovalLimits()
    limits.requestSeconds = 2
    let server = ApprovalServer(store: bench.store, actions: bench.folders, page: page, limits: limits)
    let port = (try? server.start()) ?? 0
    check(ApprovalServer.ports.contains(port), "a port of the range: \(port)")
    checkEqual(bench.store.port, Int(port), "the port is kept")
    let request = "GET / HTTP/1.1\r\nHost: mac.example\r\n\r\n"
    let good = ask(port, request)
    check(good.hasPrefix("HTTP/1.1 200 OK\r\n") && good.hasSuffix("<p>page</p>"), "the page over a socket: \(good)")
    check(good.contains("Content-Security-Policy: default-src 'none'"), "with the headers")
    check(ask(port, "GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n").hasPrefix("HTTP/1.1 403"), "wrong Host")
    check(ask(port, "PUT / HTTP/1.1\r\n\r\n").hasPrefix("HTTP/1.1 405"), "a refusal is sent")

    let started = Date()
    let slow = dial(port)
    say(slow, "GET / HTTP/1.1\r\n")
    checkEqual(hear(slow), "", "a request that does not end gets nothing")
    check(Date().timeIntervalSince(started) < 6, "and its connection is closed in time")

    let idle = (0..<16).map { _ in dial(port) }
    Thread.sleep(forTimeInterval: 0.5)
    checkEqual(ask(port, request), "", "a 17th connection is not served")
    idle.forEach { close($0) }
    Thread.sleep(forTimeInterval: 0.5)
    check(ask(port, request).hasPrefix("HTTP/1.1 200"), "served again")

    let second = try! ApprovalStore(url: URL(fileURLWithPath: bench.box + "/second.json"))
    try! second.setAddress(Bench.address)
    try! second.setPort(Int(port))
    let beside = ApprovalServer(store: second, actions: bench.folders, page: page)
    let next = (try? beside.start()) ?? 0
    check(next != port && ApprovalServer.ports.contains(next), "a port that is taken: the next free one (\(next))")
    beside.stop()
    server.stop()

    let nowhere = try! ApprovalStore(url: URL(fileURLWithPath: bench.box + "/third.json"))
    var refused: Error?
    do { try ApprovalServer(store: nowhere, actions: bench.folders, page: page).start() } catch { refused = error }
    check(refused != nil, "no address: no server")

    // While an address is set up it listens, and answers the check only.
    let setting = ApprovalServer(store: nowhere, actions: bench.folders, page: page)
    let open = (try? setting.start(settingUp: true)) ?? 0
    check(ApprovalServer.ports.contains(open), "it listens for the window that sets an address")
    check(ask(open, "GET / HTTP/1.1\r\nHost: mac.example\r\n\r\n").hasPrefix("HTTP/1.1 403"), "and serves no page")

    func checked(_ url: String, key: Data) -> AddressCheck? {
        let nonce = ApprovalStore.secureRandom(32)
        let done = DispatchSemaphore(value: 0)
        var found: AddressCheck?
        AddressChecker().check(url: URL(string: url + KarakosLogic.checkPath + "?n=" + b64(nonce))!,
                               key: key, nonce: nonce) {
            found = $0
            done.signal()
        }
        _ = done.wait(timeout: .now() + 15)
        return found
    }
    checkEqual(checked("http://127.0.0.1:\(open)", key: nowhere.checkKey), .reaches, "the check over a socket")
    checkEqual(checked("http://127.0.0.1:\(open)", key: Data(repeating: 1, count: 32)), .elsewhere, "another Mac's key")
    /// A program that reads once and answers with `reply`, whatever was sent.
    func answering(_ reply: @escaping (String) -> String) -> (socket: Int32, port: UInt16) {
        let listening = socket(AF_INET, SOCK_STREAM, 0)
        var here = sockaddr_in()
        here.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        here.sin_family = sa_family_t(AF_INET)
        here.sin_addr.s_addr = inet_addr("127.0.0.1")
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &here) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                _ = bind(listening, $0, length)
                _ = listen(listening, 4)
                return getsockname(listening, $0, &length)
            }
        }
        Thread.detachNewThread {
            while true {
                let client = accept(listening, nil, nil)
                guard client >= 0 else { return }
                var buffer = [UInt8](repeating: 0, count: 4096)
                let read = recv(client, &buffer, buffer.count, 0)
                say(client, reply(String(decoding: buffer.prefix(max(0, read)).prefix { $0 != 13 }, as: UTF8.self)))
                close(client)
            }
        }
        return (listening, UInt16(bigEndian: here.sin_port))
    }

    // A server without HTTPS answers in clear text.
    let plain = answering { _ in "HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" }
    checkEqual(checked("https://127.0.0.1:\(plain.port)", key: nowhere.checkKey), .noHTTPS, "no HTTPS there")
    close(plain.socket)

    // A program that sends the check on to this app is not this app.
    let target = open
    let redirecting = answering { line in
        let path = line.split(separator: " ").dropFirst().first.map(String.init) ?? "/"
        return "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:\(target)\(path)\r\n"
            + "Content-Length: 0\r\nConnection: close\r\n\r\n"
    }
    checkEqual(checked("http://127.0.0.1:\(redirecting.port)", key: nowhere.checkKey), .elsewhere,
               "no redirect is followed")
    close(redirecting.socket)
    setting.stop()
    checkEqual(checked("http://127.0.0.1:\(open)", key: nowhere.checkKey), .noAnswer, "nothing listens")
}
#endif

print("Tests: \(passed) passed, \(failed) failed")
exit(failed == 0 ? 0 : 1)
