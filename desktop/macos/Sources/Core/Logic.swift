import Foundation

public enum KarakosLogic {
    public static func parseProgressLine(_ line: String) -> ProgressEvent? {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix("{"), trimmed.hasSuffix("}"),
              let data = trimmed.data(using: .utf8) else {
            return nil
        }
        return try? JSONDecoder().decode(ProgressEvent.self, from: data)
    }

    public static func parseStatusJSON(_ string: String) -> VMStatus? {
        guard let data = string.trimmingCharacters(in: .whitespacesAndNewlines).data(using: .utf8) else {
            return nil
        }
        return parseStatusJSON(data)
    }

    public static func parseStatusJSON(_ data: Data) -> VMStatus? {
        try? JSONDecoder().decode(VMStatus.self, from: data)
    }

    public static func launchAction(from status: VMStatus) -> LaunchAction {
        if status.state == "absent" {
            return .showWindow(.size, needsStart: false)
        }
        let needsStart = (status.state == "stopped")
        if status.setupDone {
            return .openDashboardAndMenuBar(needsStart: needsStart)
        }
        return .showWindow(.browser, needsStart: needsStart)
    }

    public static func stateFromExitCode(_ code: Int32, setupDone: Bool) -> AppState {
        switch code {
        case 0:
            return setupDone ? .done : .browser
        case 4:
            return .unsupported
        case 1, 5:
            return .failed
        default:
            return .failed
        }
    }

    public static func menuBarState(from status: VMStatus, dashboardReachable: Bool) -> MenuBarState {
        switch status.state {
        case "stopped", "absent":
            return .stopped
        case "starting":
            return .starting
        case "running":
            if !status.setupDone {
                return .setup
            }
            return dashboardReachable ? .running : .trouble
        default:
            return .starting
        }
    }

    public static func applyProgressEvent(_ event: ProgressEvent, to steps: inout [StepLine]) {
        if let idx = steps.firstIndex(where: { $0.step == event.step }) {
            steps[idx].text = event.text
            steps[idx].status = event.status
        } else {
            steps.append(StepLine(step: event.step, text: event.text, status: event.status))
        }
    }

    public static func visibleSteps(from steps: [StepLine], maxCount: Int = 3) -> [StepLine] {
        guard maxCount > 0 else { return [] }
        if steps.count <= maxCount {
            return steps
        }
        return Array(steps.suffix(maxCount))
    }

    public static func uninstallWordMatches(_ text: String) -> Bool {
        text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "karakos"
    }

    public static func formLimits(from status: VMStatus) -> FormLimits {
        let hostMem = max(4, status.host.memory)
        let hostDisk = max(30, status.host.diskFree)
        let hostCPUs = max(1, status.host.cpus)

        let memMin = 3
        let memMax = max(memMin, (hostMem * 3) / 4)
        let memDefault = min(max(status.defaults.memory, memMin), memMax)

        let diskMin = 20
        let diskStep = 5
        let rawDiskMax = max(diskMin, hostDisk - 10)
        let diskMax = (rawDiskMax / diskStep) * diskStep
        let diskDefault = min(max(((status.defaults.disk + diskStep / 2) / diskStep) * diskStep, diskMin), diskMax)

        let cpusMin = 1
        let cpusMax = max(cpusMin, hostCPUs)
        let cpusDefault = min(max(status.defaults.cpus, cpusMin), cpusMax)

        return FormLimits(
            memoryMin: memMin,
            memoryMax: memMax,
            memoryDefault: memDefault,
            diskMin: diskMin,
            diskMax: diskMax,
            diskStep: diskStep,
            diskDefault: diskDefault,
            cpusMin: cpusMin,
            cpusMax: cpusMax,
            cpusDefault: cpusDefault,
            hostMemory: hostMem,
            hostDiskFree: hostDisk,
            hostCPUs: hostCPUs
        )
    }

    public static func clampedMemory(_ value: Int, limits: FormLimits) -> Int {
        min(max(value, limits.memoryMin), limits.memoryMax)
    }

    public static func clampedDisk(_ value: Int, limits: FormLimits) -> Int {
        let step = max(1, limits.diskStep)
        let snapped = ((value + step / 2) / step) * step
        return min(max(snapped, limits.diskMin), limits.diskMax)
    }

    public static func clampedCPUs(_ value: Int, limits: FormLimits) -> Int {
        min(max(value, limits.cpusMin), limits.cpusMax)
    }

    public static func buildCreateArguments(memory: Int, disk: Int, cpus: Int, lan: Bool) -> [String] {
        var args = [
            "create",
            "--memory", String(memory),
            "--disk", String(disk),
            "--cpus", String(cpus),
            "--progress-json",
        ]
        if lan {
            args.append("--lan")
        }
        return args
    }

    public static func buildUninstallArguments() -> [String] {
        ["uninstall", "--yes", "--progress-json"]
    }

    public static func sanitizedDetailLine(from rawLines: [String]) -> String {
        // The text above the box already shows the last progress line, so prefer what a tool said.
        let lines = rawLines.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        if let raw = lines.last(where: { parseProgressLine($0) == nil }) {
            return raw
        }
        return lines.last.flatMap(parseProgressLine)?.text ?? ""
    }

    public static func isSupportedMacOS(major: Int) -> Bool {
        major >= 13
    }

    public static func macOSVersionString(major: Int, minor: Int, patch: Int) -> String {
        if patch > 0 {
            return "\(major).\(minor).\(patch)"
        }
        return "\(major).\(minor)"
    }

    public static func cliRenderOptions(from args: [String]) -> RenderRequest? {
        var state: String?
        var output: String?
        var i = 1
        while i < args.count {
            if args[i] == "--state", i + 1 < args.count {
                state = args[i + 1]
                i += 2
            } else if args[i] == "--render", i + 1 < args.count {
                output = args[i + 1]
                i += 2
            } else {
                i += 1
            }
        }
        guard let s = state, let o = output, !s.isEmpty, !o.isEmpty else {
            return nil
        }
        return RenderRequest(stateName: s, outputPath: o)
    }

    public static func safeWebURL(from raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return nil
        }
        return url
    }
}
