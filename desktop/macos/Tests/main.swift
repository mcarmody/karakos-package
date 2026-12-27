import Foundation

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
               ["Karakos is running", "Open dashboard", "Shared folders…", "-", "Stop", "-", "Uninstall…", "Quit menu bar icon"],
               "running menu")
    checkEqual(titles(KarakosLogic.menuEntries(state: .running, kind: .vm, restart: .add(["Family photos"]))),
               ["Restarting to add Family photos…", "-", "Shared folders…", "-", "(Stop)", "(Uninstall…)", "Quit menu bar icon"],
               "restarting menu")
    checkEqual(titles(KarakosLogic.menuEntries(state: .stopped, kind: .vm, restart: .remove("Recipes")))[0],
               "Restarting the virtual machine…", "a removal adds nothing")
    for state in MenuBarState.allCases {
        check(!titles(KarakosLogic.menuEntries(state: state, kind: .local)).contains(Copy.menuSharedFolders),
              "no shared folders with Local Install (\(state.rawValue))")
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
               ["Hearth asks for a folder", "Answer…", "-", "Open dashboard", "Shared folders…", "-", "Stop", "-",
                "Uninstall…", "Quit menu bar icon"], "menu with a request")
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

print("Tests: \(passed) passed, \(failed) failed")
exit(failed == 0 ? 0 : 1)
