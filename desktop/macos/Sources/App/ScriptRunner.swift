import Darwin
import Foundation

final class ScriptRunner {
    private var activeProcess: Process?
    private var activePGID: pid_t = 0
    private let lock = NSLock()
    private var cancelled = false

    static func bundledScriptURL(for kind: InstallKind) -> URL {
        let script = KarakosLogic.script(for: kind)
        if let override = ProcessInfo.processInfo.environment[script.override], !override.isEmpty {
            return URL(fileURLWithPath: override)
        }
        if let resourceURL = Bundle.main.resourceURL {
            let candidate = resourceURL.appendingPathComponent(script.path)
            if FileManager.default.fileExists(atPath: candidate.path) {
                return candidate
            }
        }
        // Fallback for running the unbundled binary during development
        return URL(fileURLWithPath: script.path)
    }

    func run(
        kind: InstallKind,
        arguments: [String],
        onLine: @escaping (String) -> Void,
        onExit: @escaping (Int32) -> Void
    ) {
        let scriptURL = Self.bundledScriptURL(for: kind)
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
            // cancel() has to end the whole tree. Process starts its child as the leader of
            // a new group; where it does not, ask for it, and fall back to the child alone.
            if getpgid(pid) != pid { _ = setpgid(pid, pid) }
            lock.lock()
            activeProcess = proc
            activePGID = getpgid(pid) == pid ? pid : 0
            let shouldKill = cancelled
            lock.unlock()
            if shouldKill {
                cancel()
            }
        } catch {
            DispatchQueue.main.async {
                onLine("Could not start installer script: \(error.localizedDescription)")
                onExit(1)
            }
        }
    }

    /// To the script alone, not to what it started.
    func signal(_ number: Int32) {
        lock.lock()
        let proc = activeProcess
        lock.unlock()
        if let proc = proc, proc.isRunning {
            _ = kill(proc.processIdentifier, number)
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

    static func runSync(kind: InstallKind, arguments: [String], timeout: TimeInterval = 15) -> (code: Int32, stdout: String, stderr: String) {
        let scriptURL = bundledScriptURL(for: kind)
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [scriptURL.path] + arguments

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        // Set before the start: a script that ends at once would never call it.
        let sem = DispatchSemaphore(value: 0)
        proc.terminationHandler = { _ in sem.signal() }
        do {
            try proc.run()
        } catch {
            return (1, "", error.localizedDescription)
        }

        // Read while it runs, or a full pipe stops the script. Something that it left running
        // may keep the pipes open, so the end of the script counts and not the end of the pipe.
        let out = PipeText(outPipe)
        let err = PipeText(errPipe)
        if sem.wait(timeout: .now() + timeout) == .timedOut {
            proc.terminate()
            return (1, "", "Timed out")
        }
        return (proc.terminationStatus, out.finish(), err.finish())
    }
}

/// Collects what a pipe delivers, on its own queue.
private final class PipeText {
    private let handle: FileHandle
    private let done = DispatchSemaphore(value: 0)
    private let lock = NSLock()
    private var data = Data()

    init(_ pipe: Pipe) {
        handle = pipe.fileHandleForReading
        handle.readabilityHandler = { [weak self] h in
            let chunk = h.availableData
            guard let self = self else { return }
            if chunk.isEmpty {
                h.readabilityHandler = nil
                self.done.signal()
            } else {
                self.lock.lock()
                self.data.append(chunk)
                self.lock.unlock()
            }
        }
    }

    func finish() -> String {
        _ = done.wait(timeout: .now() + 1)
        handle.readabilityHandler = nil
        lock.lock()
        defer { lock.unlock() }
        return String(data: data, encoding: .utf8) ?? ""
    }
}
