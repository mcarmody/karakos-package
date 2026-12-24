using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;

namespace KarakosSetup
{
    public class ScriptResult
    {
        public int ExitCode { get; set; }
        public string StdOut { get; set; }
        public string StdErr { get; set; }

        public ScriptResult()
        {
            ExitCode = 1;
            StdOut = "";
            StdErr = "";
        }
    }

    public class ScriptRunner
    {
        private const string ResourceName = "KarakosSetup.karakos-vm.ps1";
        private readonly object _lock = new object();
        private Process _current;

        public string InstallRoot { get; private set; }
        public string ScriptPath { get; private set; }

        public ScriptRunner()
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (string.IsNullOrEmpty(localAppData))
            {
                localAppData = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "AppData", "Local");
            }
            InstallRoot = Path.Combine(localAppData, "Karakos");
            ScriptPath = Path.Combine(InstallRoot, "bin", "karakos-vm.ps1");
        }

        // Windows starts the app at sign-in from here: a file in Downloads gets deleted.
        public string InstalledExePath
        {
            get { return Path.Combine(InstallRoot, "KarakosSetup.exe"); }
        }

        public string EnsureExeInstalled()
        {
            string self = Assembly.GetExecutingAssembly().Location;
            string dest = InstalledExePath;
            if (string.Equals(self, dest, StringComparison.OrdinalIgnoreCase))
            {
                return dest;
            }
            try
            {
                Directory.CreateDirectory(InstallRoot);
                File.Copy(self, dest, true);
            }
            catch
            {
            }
            return File.Exists(dest) ? dest : self;
        }

        // The running file cannot delete itself, so a hidden command does it a moment later.
        public void RemoveInstallRootAfterExit()
        {
            string self = Assembly.GetExecutingAssembly().Location;
            if (!string.Equals(self, InstalledExePath, StringComparison.OrdinalIgnoreCase))
            {
                return;
            }
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(
                    "cmd.exe", "/c ping -n 4 127.0.0.1 >nul & rmdir /s /q \"" + InstallRoot + "\"");
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WorkingDirectory = Path.GetTempPath();
                Process.Start(psi);
            }
            catch
            {
            }
        }

        public string EnsureScriptUnpacked()
        {
            string binDir = Path.GetDirectoryName(ScriptPath);
            if (!Directory.Exists(binDir))
            {
                Directory.CreateDirectory(binDir);
            }

            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream stream = asm.GetManifestResourceStream(ResourceName))
            {
                if (stream == null)
                {
                    if (File.Exists(ScriptPath))
                    {
                        return ScriptPath;
                    }
                    throw new InvalidOperationException("Embedded script resource not found: " + ResourceName);
                }
                using (MemoryStream ms = new MemoryStream())
                {
                    stream.CopyTo(ms);
                    byte[] expected = ms.ToArray();
                    bool write = true;
                    if (File.Exists(ScriptPath))
                    {
                        byte[] existing = File.ReadAllBytes(ScriptPath);
                        if (existing.Length == expected.Length)
                        {
                            bool same = true;
                            for (int i = 0; i < existing.Length; i++)
                            {
                                if (existing[i] != expected[i])
                                {
                                    same = false;
                                    break;
                                }
                            }
                            write = !same;
                        }
                    }
                    if (write)
                    {
                        File.WriteAllBytes(ScriptPath, expected);
                    }
                }
            }
            return ScriptPath;
        }

        private ProcessStartInfo CreateStartInfo(IList<string> scriptArgs)
        {
            string path = EnsureScriptUnpacked();
            List<string> args = new List<string>();
            args.Add("-NoProfile");
            args.Add("-ExecutionPolicy");
            args.Add("Bypass");
            args.Add("-File");
            args.Add(path);
            if (scriptArgs != null)
            {
                for (int i = 0; i < scriptArgs.Count; i++)
                {
                    args.Add(scriptArgs[i]);
                }
            }

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = "powershell.exe";
            psi.Arguments = Logic.BuildArgumentString(args);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.StandardErrorEncoding = Encoding.UTF8;
            return psi;
        }

        public ScriptResult RunStatus()
        {
            return RunAndCapture(new string[] { "status", "-Json" });
        }

        public ScriptResult RunAndCapture(IList<string> scriptArgs)
        {
            ScriptResult res = new ScriptResult();
            try
            {
                ProcessStartInfo psi = CreateStartInfo(scriptArgs);
                using (Process proc = new Process())
                {
                    proc.StartInfo = psi;
                    proc.Start();
                    // Both pipes at the same time: a full one would stop the script.
                    Task<string> err = proc.StandardError.ReadToEndAsync();
                    string outText = proc.StandardOutput.ReadToEnd();
                    string errText = err.Result;
                    proc.WaitForExit();
                    res.ExitCode = proc.ExitCode;
                    res.StdOut = outText ?? "";
                    res.StdErr = errText ?? "";
                }
            }
            catch (Exception ex)
            {
                res.ExitCode = 1;
                res.StdErr = ex.Message;
            }
            return res;
        }

        public int RunStreaming(IList<string> scriptArgs, Action<string> onLine, Action<string> onErrorLine)
        {
            Process proc = null;
            try
            {
                ProcessStartInfo psi = CreateStartInfo(scriptArgs);
                proc = new Process();
                proc.StartInfo = psi;
                proc.EnableRaisingEvents = true;

                lock (_lock)
                {
                    _current = proc;
                }

                proc.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (e.Data != null && onLine != null)
                    {
                        onLine(e.Data);
                    }
                };
                proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (e.Data != null && onErrorLine != null)
                    {
                        onErrorLine(e.Data);
                    }
                };

                proc.Start();
                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();
                proc.WaitForExit();
                return proc.ExitCode;
            }
            catch (Exception ex)
            {
                if (onErrorLine != null)
                {
                    onErrorLine(ex.Message);
                }
                return 1;
            }
            finally
            {
                lock (_lock)
                {
                    if (_current == proc)
                    {
                        _current = null;
                    }
                }
                if (proc != null)
                {
                    proc.Dispose();
                }
            }
        }

        public void KillCurrent()
        {
            Process p;
            lock (_lock)
            {
                p = _current;
            }
            if (p != null)
            {
                try
                {
                    if (!p.HasExited)
                    {
                        // With its children: the script alone would leave wsl.exe at work.
                        ProcessStartInfo psi = new ProcessStartInfo("taskkill.exe", "/PID " + p.Id + " /T /F");
                        psi.UseShellExecute = false;
                        psi.CreateNoWindow = true;
                        using (Process k = Process.Start(psi))
                        {
                            k.WaitForExit(10000);
                        }
                    }
                }
                catch
                {
                }
            }
        }
    }
}
