import Darwin
import Foundation

final class ScriptRunner {
    private var activeProcess: Process?
    private var activePGID: pid_t = 0
    private let lock = NSLock()
    private var cancelled = false

    static func bundledScriptURL() -> URL {
        if let override = ProcessInfo.processInfo.environment["KARAKOS_VM_SCRIPT"], !override.isEmpty {
            return URL(fileURLWithPath: override)
        }
        if let resourceURL = Bundle.main.resourceURL {
            let candidate = resourceURL.appendingPathComponent("bin/vm/karakos-vm.sh")
            if FileManager.default.fileExists(atPath: candidate.path) {
                return candidate
            }
        }
        // Fallback for running the unbundled binary during development
        return URL(fileURLWithPath: "bin/vm/karakos-vm.sh")
    }

    func run(
        arguments: [String],
        onLine: @escaping (String) -> Void,
        onExit: @escaping (Int32) -> Void
    ) {
        let scriptURL = Self.bundledScriptURL()
        let proc = Process()
        // Run via /bin/bash with an explicit argument list — never build a shell string.
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [scriptURL.path] + arguments

        var env = ProcessInfo.processInfo.environment
        if env["PATH"] == nil {
            env["PATH"] = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        }
        proc.environment = env

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        let lineQueue = DispatchQueue(label: "io.karakos.app.script-output")
        var outBuf = Data()
        var errBuf = Data()

        func flushLines(from buffer: inout Data, isEOF: Bool) {
            while let nl = buffer.firstIndex(of: 0x0A) {
                let slice = buffer[buffer.startIndex..<nl]
                buffer.removeSubrange(buffer.startIndex...nl)
                if let str = String(data: slice, encoding: .utf8) {
                    let clean = str.trimmingCharacters(in: CharacterSet(charactersIn: "\r"))
                    DispatchQueue.main.async { onLine(clean) }
                }
            }
            if isEOF && !buffer.isEmpty {
                let slice = buffer
                buffer.removeAll()
                if let str = String(data: slice, encoding: .utf8) {
                    let clean = str.trimmingCharacters(in: CharacterSet(charactersIn: "\r\n"))
                    if !clean.isEmpty {
                        DispatchQueue.main.async { onLine(clean) }
                    }
                }
            }
        }

        outPipe.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            lineQueue.async {
                if data.isEmpty {
                    handle.readabilityHandler = nil
                    flushLines(from: &outBuf, isEOF: true)
                } else {
                    outBuf.append(data)
                    flushLines(from: &outBuf, isEOF: false)
                }
            }
        }

        errPipe.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            lineQueue.async {
                if data.isEmpty {
                    handle.readabilityHandler = nil
                    flushLines(from: &errBuf, isEOF: true)
                } else {
                    errBuf.append(data)
                    flushLines(from: &errBuf, isEOF: false)
                }
            }
        }

        proc.terminationHandler = { [weak self] process in
            outPipe.fileHandleForReading.readabilityHandler = nil
            errPipe.fileHandleForReading.readabilityHandler = nil
            let remOut = outPipe.fileHandleForReading.readDataToEndOfFile()
            let remErr = errPipe.fileHandleForReading.readDataToEndOfFile()
            lineQueue.sync {
                if !remOut.isEmpty { outBuf.append(remOut) }
                flushLines(from: &outBuf, isEOF: true)
                if !remErr.isEmpty { errBuf.append(remErr) }
                flushLines(from: &errBuf, isEOF: true)
            }
            self?.lock.lock()
            self?.activeProcess = nil
            self?.activePGID = 0
            self?.lock.unlock()
            let code = process.terminationStatus
            DispatchQueue.main.async { onExit(code) }
        }

        lock.lock()
        cancelled = false
        lock.unlock()

        do {
            try proc.run()
            let pid = proc.processIdentifier
            // Put the child in its own process group so cancel() terminates the entire tree.
            _ = setpgid(pid, pid)
            lock.lock()
            activeProcess = proc
            activePGID = pid
            let shouldKill = cancelled
            lock.unlock()
            if shouldKill {
                killProcessGroup(pid)
            }
        } catch {
            DispatchQueue.main.async {
                onLine("Could not start installer script: \(error.localizedDescription)")
                onExit(1)
            }
        }
    }

    func cancel() {
        lock.lock()
        cancelled = true
        let pgid = activePGID
        let proc = activeProcess
        lock.unlock()
        if pgid > 0 {
            killProcessGroup(pgid)
        } else if let proc = proc, proc.isRunning {
            proc.terminate()
        }
    }

    private func killProcessGroup(_ pgid: pid_t) {
        _ = kill(-pgid, SIGTERM)
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 2.0) {
            _ = kill(-pgid, SIGKILL)
        }
    }

    static func runSync(arguments: [String], timeout: TimeInterval = 15) -> (code: Int32, stdout: String, stderr: String) {
        let scriptURL = bundledScriptURL()
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [scriptURL.path] + arguments

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        do {
            try proc.run()
        } catch {
            return (1, "", error.localizedDescription)
        }

        let sem = DispatchSemaphore(value: 0)
        proc.terminationHandler = { _ in sem.signal() }
        if sem.wait(timeout: .now() + timeout) == .timedOut {
            proc.terminate()
            return (1, "", "Timed out")
        }

        let out = String(data: outPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        let err = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        return (proc.terminationStatus, out, err)
    }
}
