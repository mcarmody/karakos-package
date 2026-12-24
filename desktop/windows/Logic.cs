using System;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace KarakosSetup
{
    public enum AppState
    {
        Size,
        Limit,
        WslConfig,
        Admin,
        Starting,
        Progress,
        Restart,
        Resumed,
        Cancel,
        Browser,
        Done,
        Failed,
        Unsupported,
        Taken,
        Uninstall,
        Removing,
        Gone
    }

    public enum TrayState
    {
        Running,
        Stopped,
        Starting,
        Setup,
        Trouble
    }

    public class ProgressEvent
    {
        public string Step { get; set; }
        public string Status { get; set; }
        public string Text { get; set; }
        public int? Percent { get; set; }

        public ProgressEvent()
        {
            Step = "";
            Status = "running";
            Text = "";
            Percent = null;
        }
    }

    public class StatusInfo
    {
        public string State { get; set; }
        public bool SetupDone { get; set; }
        public string DashboardUrl { get; set; }
        public string Version { get; set; }
        public int DefaultsMemory { get; set; }
        public int DefaultsDisk { get; set; }
        public int DefaultsCpus { get; set; }
        public int HostMemory { get; set; }
        public int HostDiskFree { get; set; }
        public int HostCpus { get; set; }
        public string WslConfigNote { get; set; }
        public bool WslInstalled { get; set; }

        public StatusInfo()
        {
            State = "absent";
            SetupDone = false;
            DashboardUrl = "";
            Version = "";
            DefaultsMemory = 4;
            DefaultsDisk = 30;
            DefaultsCpus = 2;
            // Zero means that the script could not read it; the window then names no number.
            HostMemory = 0;
            HostDiskFree = 0;
            HostCpus = 0;
            WslConfigNote = "";
            WslInstalled = true;
        }

        // The numbers in the drawings.
        public static StatusInfo Example()
        {
            StatusInfo s = new StatusInfo();
            s.HostMemory = 16;
            s.HostDiskFree = 212;
            s.HostCpus = 8;
            return s;
        }
    }

    public class FormLimits
    {
        public int MemoryMin { get; set; }
        public int MemoryMax { get; set; }
        public int MemoryDefault { get; set; }
        public int DiskMin { get; set; }
        public int DiskMax { get; set; }
        public int DiskDefault { get; set; }
        public int CpusMin { get; set; }
        public int CpusMax { get; set; }
        public int CpusDefault { get; set; }
    }

    public class StateCopy
    {
        public string Heading { get; set; }
        public string Text { get; set; }
        public string MainButton { get; set; }
        public string OtherButton { get; set; }
        public int LitRays { get; set; }
        public bool Busy { get; set; }
        public bool Tall { get; set; }
        public bool Shield { get; set; }
        public bool HasDetails { get; set; }
        public bool Danger { get; set; }

        public StateCopy()
        {
            Heading = "";
            Text = "";
            MainButton = "";
            OtherButton = "";
            LitRays = 0;
            Busy = false;
            Tall = false;
            Shield = false;
            HasDetails = false;
            Danger = false;
        }
    }

    public class TrayMenuSpec
    {
        public string Header { get; set; }
        public string BoldAction { get; set; }
        public List<string> Items { get; set; }

        public TrayMenuSpec()
        {
            Header = "";
            BoldAction = "";
            Items = new List<string>();
        }
    }

    public class CliOptions
    {
        public bool Resume { get; set; }
        public bool Tray { get; set; }
        public bool Uninstall { get; set; }
        public string RenderState { get; set; }
        public string RenderPath { get; set; }
        public int ScalePercent { get; set; }

        // The choices of the size window, kept over the restart that WSL needs.
        public int Disk { get; set; }
        public int Memory { get; set; }
        public int Cpus { get; set; }
        public bool Lan { get; set; }
        public bool Yes { get; set; }

        // What Windows runs once after the restart.
        public string ToResumeArguments()
        {
            List<string> a = new List<string>();
            a.Add("--resume");
            if (Disk > 0) { a.Add("--disk"); a.Add(Disk.ToString()); }
            if (Memory > 0) { a.Add("--memory"); a.Add(Memory.ToString()); }
            if (Cpus > 0) { a.Add("--cpus"); a.Add(Cpus.ToString()); }
            if (Lan) { a.Add("--lan"); }
            if (Yes) { a.Add("--yes"); }
            return string.Join(" ", a.ToArray());
        }

        // The command line of `karakos-vm.ps1 create`.
        public List<string> ToCreateArguments()
        {
            List<string> a = new List<string>();
            a.Add("create");
            a.Add("-Gui");
            a.Add("-ProgressJson");
            if (Disk > 0) { a.Add("-Disk"); a.Add(Disk.ToString()); }
            if (Memory > 0) { a.Add("-Memory"); a.Add(Memory.ToString()); }
            if (Cpus > 0) { a.Add("-Cpus"); a.Add(Cpus.ToString()); }
            if (Lan) { a.Add("-Lan"); }
            if (Yes) { a.Add("-Yes"); }
            if (Resume) { a.Add("-Resumed"); }
            return a;
        }

        private static int Number(string text, int min, int max)
        {
            int val;
            return int.TryParse(text, out val) && val >= min && val <= max ? val : 0;
        }

        public CliOptions()
        {
            RenderState = "";
            RenderPath = "";
            ScalePercent = 100;
        }

        public static CliOptions Parse(string[] args)
        {
            CliOptions opts = new CliOptions();
            if (args == null)
            {
                return opts;
            }
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--resume")
                {
                    opts.Resume = true;
                }
                else if (a == "--tray")
                {
                    opts.Tray = true;
                }
                else if (a == "--uninstall")
                {
                    opts.Uninstall = true;
                }
                else if (a == "--lan")
                {
                    opts.Lan = true;
                }
                else if (a == "--yes")
                {
                    opts.Yes = true;
                }
                else if (a == "--disk" && i + 1 < args.Length)
                {
                    opts.Disk = Number(args[++i], 1, 100000);
                }
                else if (a == "--memory" && i + 1 < args.Length)
                {
                    opts.Memory = Number(args[++i], 1, 10000);
                }
                else if (a == "--cpus" && i + 1 < args.Length)
                {
                    opts.Cpus = Number(args[++i], 1, 1000);
                }
                else if (a == "--state" && i + 1 < args.Length)
                {
                    opts.RenderState = args[++i];
                }
                else if (a == "--render" && i + 1 < args.Length)
                {
                    opts.RenderPath = args[++i];
                }
                else if (a == "--scale" && i + 1 < args.Length)
                {
                    int val;
                    if (int.TryParse(args[++i], out val) && val >= 100 && val <= 300)
                    {
                        opts.ScalePercent = val;
                    }
                }
            }
            return opts;
        }
    }

    public class ProgressStep
    {
        public string Step { get; set; }
        public string Status { get; set; }
        public string Text { get; set; }

        public ProgressStep(string step, string status, string text)
        {
            Step = step ?? "";
            Status = status ?? "running";
            Text = text ?? "";
        }
    }

    public class ProgressTracker
    {
        private readonly List<ProgressStep> _steps;
        private readonly List<string> _details;
        // Two reader threads write here while the window reads.
        private readonly object _gate = new object();

        public string LastStep { get; private set; }
        public string LastText { get; private set; }
        public int? LastPercent { get; private set; }
        // The sentence of the last step that failed; it is written for the person.
        public string FailedText { get; private set; }

        public ProgressTracker()
        {
            _steps = new List<ProgressStep>();
            _details = new List<string>();
            LastStep = "";
            LastText = "";
            LastPercent = null;
            FailedText = "";
        }

        // For a new try: old steps and old errors go, the details stay.
        public void Restart()
        {
            lock (_gate)
            {
                _steps.Clear();
                LastStep = "";
                LastText = "";
                LastPercent = null;
                FailedText = "";
            }
        }

        public void Seed(string step, string status, string text)
        {
            lock (_gate)
            {
                _steps.Add(new ProgressStep(step, status, text));
                LastStep = step ?? "";
                LastText = text ?? "";
            }
        }

        public void Record(ProgressEvent ev)
        {
            lock (_gate)
            {
                if (ev == null)
                {
                    return;
                }
                string stepKey = string.IsNullOrEmpty(ev.Step) ? "step" : ev.Step;
                string safeText = Logic.SanitizeDetailLine(ev.Text ?? "");
                LastStep = stepKey;
                if (!string.IsNullOrEmpty(safeText))
                {
                    LastText = safeText;
                }
                if (ev.Status == "failed" && !string.IsNullOrEmpty(safeText))
                {
                    FailedText = safeText;
                }
                if (ev.Percent.HasValue)
                {
                    LastPercent = ev.Percent.Value;
                }
                else if (ev.Status == "running")
                {
                    LastPercent = null;
                }

                if (stepKey != "info")
                {
                    bool found = false;
                    for (int i = 0; i < _steps.Count; i++)
                    {
                        if (_steps[i].Step == stepKey)
                        {
                            _steps[i].Status = ev.Status ?? "running";
                            if (!string.IsNullOrEmpty(safeText))
                            {
                                _steps[i].Text = safeText;
                            }
                            found = true;
                            break;
                        }
                    }
                    if (!found)
                    {
                        _steps.Add(new ProgressStep(stepKey, ev.Status ?? "running", safeText));
                    }
                }

                if (!string.IsNullOrEmpty(safeText))
                {
                    _details.Add(stepKey + ": " + safeText);
                }
            }
        }

        public void RecordRawLine(string line)
        {
            lock (_gate)
            {
                string safe = Logic.SanitizeDetailLine(line ?? "");
                if (!string.IsNullOrEmpty(safe))
                {
                    _details.Add(safe);
                    LastText = safe;
                }
            }
        }

        public List<ProgressStep> GetVisibleSteps()
        {
            lock (_gate)
            {
                List<ProgressStep> result = new List<ProgressStep>();
                int start = _steps.Count > 3 ? _steps.Count - 3 : 0;
                for (int i = start; i < _steps.Count; i++)
                {
                    result.Add(_steps[i]);
                }
                return result;
            }
        }

        public string GetDetailsText()
        {
            lock (_gate)
            {
                return string.Join(Environment.NewLine, _details.ToArray());
            }
        }

        public string GetLastLine()
        {
            lock (_gate)
            {
                if (_details.Count > 0)
                {
                    return _details[_details.Count - 1];
                }
                return LastText ?? "";
            }
        }
    }

    public static class Logic
    {
        public static readonly string[] AllRenderStateNames = new string[]
        {
            "size", "limit", "wslconfig", "admin", "starting", "progress", "restart",
            "resumed", "cancel", "browser", "done", "failed", "unsupported",
            "taken", "uninstall", "removing", "gone"
        };

        public const string MicrosoftWslGuideUrl = "https://learn.microsoft.com/windows/wsl/troubleshooting";

        private static readonly Regex SecretQueryPattern = new Regex(
            @"(?i)\b(token|password|passwd|secret|api_key|apikey|oauth|code)=([^\s&""']+)",
            RegexOptions.Compiled);

        public static string SanitizeDetailLine(string line)
        {
            if (string.IsNullOrEmpty(line))
            {
                return "";
            }
            return SecretQueryPattern.Replace(line, "$1=[REDACTED]");
        }

        public static string QuoteArgument(string value)
        {
            if (value == null)
            {
                return "\"\"";
            }
            if (value.Length > 0 && value.IndexOfAny(new char[] { ' ', '\t', '\n', '\r', '"' }) < 0)
            {
                return value;
            }
            StringBuilder sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(c);
                }
            }
            if (backslashes > 0)
            {
                sb.Append('\\', backslashes * 2);
            }
            sb.Append('"');
            return sb.ToString();
        }

        public static bool IsWebAddress(string text)
        {
            Uri uri;
            return Uri.TryCreate((text ?? "").Trim(), UriKind.Absolute, out uri)
                && (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps);
        }

        public static string BuildArgumentString(IEnumerable<string> args)
        {
            List<string> parts = new List<string>();
            if (args != null)
            {
                foreach (string a in args)
                {
                    parts.Add(QuoteArgument(a));
                }
            }
            return string.Join(" ", parts.ToArray());
        }

        public static ProgressEvent ParseProgressLine(string line)
        {
            if (string.IsNullOrEmpty(line))
            {
                return null;
            }
            string trimmed = line.Trim().Trim('\uFEFF');
            if (!trimmed.StartsWith("{") || !trimmed.EndsWith("}"))
            {
                return null;
            }
            try
            {
                JavaScriptSerializer js = new JavaScriptSerializer();
                Dictionary<string, object> dict = js.Deserialize<Dictionary<string, object>>(trimmed);
                if (dict == null || !dict.ContainsKey("step"))
                {
                    return null;
                }
                ProgressEvent ev = new ProgressEvent();
                ev.Step = GetString(dict, "step", "");
                ev.Status = GetString(dict, "status", "running");
                ev.Text = GetString(dict, "text", "");
                if (dict.ContainsKey("percent") && dict["percent"] != null)
                {
                    int pct;
                    if (int.TryParse(Convert.ToString(dict["percent"]), out pct))
                    {
                        if (pct < 0) pct = 0;
                        if (pct > 100) pct = 100;
                        ev.Percent = pct;
                    }
                }
                return ev;
            }
            catch
            {
                return null;
            }
        }

        public static StatusInfo ParseStatusJson(string json)
        {
            // Null when the answer cannot be read: a guess would look like this PC's own numbers.
            StatusInfo info = new StatusInfo();
            if (string.IsNullOrEmpty(json))
            {
                return null;
            }
            try
            {
                JavaScriptSerializer js = new JavaScriptSerializer();
                Dictionary<string, object> dict = js.Deserialize<Dictionary<string, object>>(json.Trim().Trim('\uFEFF'));
                if (dict == null || !dict.ContainsKey("state"))
                {
                    return null;
                }
                info.State = GetString(dict, "state", "absent");
                info.SetupDone = GetBool(dict, "setup_done", false);
                info.DashboardUrl = GetString(dict, "dashboard_url", "");
                info.Version = GetString(dict, "version", "");
                info.WslConfigNote = GetString(dict, "wslconfig_note", "");
                info.WslInstalled = GetBool(dict, "wsl_installed", true);

                Dictionary<string, object> defaults = GetDict(dict, "defaults");
                if (defaults != null)
                {
                    info.DefaultsMemory = GetInt(defaults, "memory", info.DefaultsMemory);
                    info.DefaultsDisk = GetInt(defaults, "disk", info.DefaultsDisk);
                    info.DefaultsCpus = GetInt(defaults, "cpus", info.DefaultsCpus);
                }
                Dictionary<string, object> host = GetDict(dict, "host");
                if (host != null)
                {
                    info.HostMemory = GetInt(host, "memory", info.HostMemory);
                    info.HostDiskFree = GetInt(host, "disk_free", info.HostDiskFree);
                    info.HostCpus = GetInt(host, "cpus", info.HostCpus);
                }
            }
            catch
            {
                return null;
            }
            return info;
        }

        public static AppState StatusToState(StatusInfo status, bool resumeFlag, bool uninstallFlag)
        {
            if (uninstallFlag)
            {
                return AppState.Uninstall;
            }
            if (resumeFlag)
            {
                return AppState.Resumed;
            }
            if (status == null || string.IsNullOrEmpty(status.State) || status.State == "absent")
            {
                return AppState.Size;
            }
            if (status.State == "stopped")
            {
                // Only a running machine can say whether its setup is done.
                return AppState.Starting;
            }
            if (!status.SetupDone)
            {
                return AppState.Browser;
            }
            return AppState.Done;
        }

        public static AppState ExitCodeToState(int exitCode, string lastStep, string lastText)
        {
            if (exitCode == 0)
            {
                return AppState.Browser;
            }
            if (exitCode == 3)
            {
                return AppState.Restart;
            }
            if (exitCode == 4)
            {
                string step = (lastStep ?? "").Trim().ToLowerInvariant();
                string text = (lastText ?? "").ToLowerInvariant();
                if (step == "taken" || text.Contains("another linux machine") || text.Contains("already called"))
                {
                    return AppState.Taken;
                }
                return AppState.Unsupported;
            }
            return AppState.Failed;
        }

        public static FormLimits ComputeFormLimits(StatusInfo status)
        {
            if (status == null)
            {
                status = new StatusInfo();
            }
            int hostMem = status.HostMemory > 0 ? status.HostMemory : 64;
            int hostDisk = status.HostDiskFree > 0 ? status.HostDiskFree : 1000;
            int hostCpus = status.HostCpus > 0 ? status.HostCpus : 64;

            FormLimits lim = new FormLimits();
            lim.MemoryMin = 3;
            lim.MemoryMax = Math.Max(3, (int)Math.Floor(hostMem * 0.75));
            lim.MemoryDefault = Clamp(status.DefaultsMemory > 0 ? status.DefaultsMemory : 4, lim.MemoryMin, lim.MemoryMax);

            lim.DiskMin = 20;
            lim.DiskMax = Math.Max(20, hostDisk - 10);
            lim.DiskDefault = Clamp(status.DefaultsDisk > 0 ? status.DefaultsDisk : 30, lim.DiskMin, lim.DiskMax);

            lim.CpusMin = 1;
            lim.CpusMax = Math.Max(1, hostCpus);
            lim.CpusDefault = Clamp(status.DefaultsCpus > 0 ? status.DefaultsCpus : 2, lim.CpusMin, lim.CpusMax);

            return lim;
        }

        public static string BuildWslConfigPreview(bool useLimit, int memoryGiB, int cpus, bool lan)
        {
            if (!useLimit && !lan)
            {
                return "";
            }
            List<string> lines = new List<string>();
            lines.Add("[wsl2]");
            if (useLimit)
            {
                if (memoryGiB > 0)
                {
                    lines.Add("memory=" + memoryGiB + "GB");
                }
                if (cpus > 0)
                {
                    lines.Add("processors=" + cpus);
                }
            }
            if (lan)
            {
                lines.Add("networkingMode=mirrored");
            }
            return string.Join("\n", lines.ToArray());
        }

        public static bool ConfirmMatches(string input)
        {
            if (input == null)
            {
                return false;
            }
            return input.Trim().ToLowerInvariant() == "karakos";
        }

        public static TrayState ResolveTrayState(StatusInfo status, int noAnswerSeconds)
        {
            if (status == null)
            {
                return TrayState.Stopped;
            }
            string st = (status.State ?? "").Trim().ToLowerInvariant();
            if (st == "starting")
            {
                return TrayState.Starting;
            }
            if (st == "stopped" || st == "absent")
            {
                return TrayState.Stopped;
            }
            if (!status.SetupDone)
            {
                return TrayState.Setup;
            }
            if (st == "running" && noAnswerSeconds >= 30)
            {
                return TrayState.Trouble;
            }
            return TrayState.Running;
        }

        public static TrayMenuSpec GetTrayMenuSpec(TrayState state)
        {
            TrayMenuSpec spec = new TrayMenuSpec();
            switch (state)
            {
                case TrayState.Running:
                    spec.Header = "Karakos is running";
                    spec.BoldAction = "Open dashboard";
                    spec.Items.Add("Open dashboard");
                    spec.Items.Add("-");
                    spec.Items.Add("Stop");
                    spec.Items.Add("-");
                    spec.Items.Add("Uninstall...");
                    spec.Items.Add("Close this icon");
                    break;
                case TrayState.Stopped:
                    spec.Header = "Karakos is stopped";
                    spec.BoldAction = "";
                    spec.Items.Add("Start");
                    spec.Items.Add("-");
                    spec.Items.Add("Uninstall...");
                    spec.Items.Add("Close this icon");
                    break;
                case TrayState.Starting:
                    spec.Header = "Karakos is starting...";
                    spec.BoldAction = "";
                    spec.Items.Add("Stop");
                    spec.Items.Add("-");
                    spec.Items.Add("Uninstall...");
                    spec.Items.Add("Close this icon");
                    break;
                case TrayState.Setup:
                    spec.Header = "Setup is not finished";
                    spec.BoldAction = "Open setup";
                    spec.Items.Add("Open setup");
                    spec.Items.Add("-");
                    spec.Items.Add("Stop");
                    spec.Items.Add("-");
                    spec.Items.Add("Uninstall...");
                    spec.Items.Add("Close this icon");
                    break;
                case TrayState.Trouble:
                    spec.Header = "Karakos is not answering";
                    spec.BoldAction = "Try again";
                    spec.Items.Add("Try again");
                    spec.Items.Add("-");
                    spec.Items.Add("Stop");
                    spec.Items.Add("-");
                    spec.Items.Add("Uninstall...");
                    spec.Items.Add("Close this icon");
                    break;
            }
            return spec;
        }

        public static bool TryParseState(string name, out AppState state)
        {
            state = AppState.Size;
            if (string.IsNullOrEmpty(name))
            {
                return false;
            }
            switch (name.Trim().ToLowerInvariant())
            {
                case "size": state = AppState.Size; return true;
                case "limit": state = AppState.Limit; return true;
                case "wslconfig": state = AppState.WslConfig; return true;
                case "admin": state = AppState.Admin; return true;
                case "starting": state = AppState.Starting; return true;
                case "progress": state = AppState.Progress; return true;
                case "restart": state = AppState.Restart; return true;
                case "resumed": state = AppState.Resumed; return true;
                case "cancel": state = AppState.Cancel; return true;
                case "browser": state = AppState.Browser; return true;
                case "done": state = AppState.Done; return true;
                case "failed": state = AppState.Failed; return true;
                case "unsupported": state = AppState.Unsupported; return true;
                case "taken": state = AppState.Taken; return true;
                case "uninstall": state = AppState.Uninstall; return true;
                case "removing": state = AppState.Removing; return true;
                case "gone": state = AppState.Gone; return true;
                default: return false;
            }
        }

        public static StateCopy GetCopy(AppState state)
        {
            StateCopy c = new StateCopy();
            switch (state)
            {
                case AppState.Size:
                case AppState.Limit:
                    c.Heading = "Install Karakos on this PC";
                    c.Text = "Karakos runs in a private Linux machine of its own, apart from your files. It uses a part of Windows called WSL.";
                    c.MainButton = "Install";
                    c.OtherButton = "Cancel";
                    c.LitRays = 0;
                    c.Tall = true;
                    break;
                case AppState.WslConfig:
                    c.Heading = "Change a setting for all Linux apps?";
                    c.Text = "Windows keeps one limit for every Linux app on this PC, not one for each. Karakos will add these lines to the file .wslconfig and keep a copy of the old file.";
                    c.MainButton = "Change it";
                    c.OtherButton = "Leave it as it is";
                    c.LitRays = 0;
                    break;
                case AppState.Admin:
                    c.Heading = "Windows needs a part it does not have yet";
                    c.Text = "Karakos will turn on WSL, which comes from Microsoft. Windows asks for permission first. After this, the PC may need a restart.";
                    c.MainButton = "Continue";
                    c.OtherButton = "Cancel";
                    c.Shield = true;
                    c.LitRays = 0;
                    break;
                case AppState.Starting:
                    c.Heading = "Starting Karakos";
                    c.Text = "This takes a few seconds.";
                    c.LitRays = 2;
                    c.Busy = true;
                    break;
                case AppState.Progress:
                    c.Heading = "Installing Karakos";
                    c.Text = "Keep this PC awake and online. When this part is done, your browser opens for the questions.";
                    c.MainButton = "";
                    c.OtherButton = "Cancel";
                    c.HasDetails = true;
                    c.LitRays = 2;
                    c.Busy = true;
                    break;
                case AppState.Restart:
                    c.Heading = "Restart this PC to go on";
                    c.Text = "WSL is installed and needs one restart. Save your work first. After you sign in again, this window opens by itself and goes on from here.";
                    c.MainButton = "Restart now";
                    c.OtherButton = "Later";
                    c.LitRays = 1;
                    break;
                case AppState.Resumed:
                    c.Heading = "Welcome back";
                    c.Text = "The restart is done. Karakos goes on where it stopped.";
                    c.MainButton = "";
                    c.OtherButton = "Cancel";
                    c.HasDetails = true;
                    c.LitRays = 1;
                    c.Busy = true;
                    break;
                case AppState.Cancel:
                    c.Heading = "Stop installing?";
                    c.Text = "What is already downloaded stays, so the next try starts from here.";
                    c.MainButton = "Keep installing";
                    c.OtherButton = "Stop";
                    c.LitRays = 2;
                    break;
                case AppState.Browser:
                    c.Heading = "Go on in your browser";
                    c.Text = "Setup is open in your browser. Give Karakos a name, sign in to Claude and connect Discord there. This window waits for you.";
                    c.MainButton = "Open setup again";
                    c.OtherButton = "";
                    c.LitRays = 3;
                    c.Busy = true;
                    break;
                case AppState.Done:
                    c.Heading = "Karakos is running";
                    c.Text = "It starts by itself when you sign in to Windows. Find it by the clock, at the right end of the taskbar.";
                    c.MainButton = "Open dashboard";
                    c.OtherButton = "Close";
                    c.LitRays = 6;
                    break;
                case AppState.Failed:
                    c.Heading = "The installation stopped";
                    c.Text = "The Ubuntu download did not finish. Check the internet connection, then try again. Finished steps are kept.";
                    c.MainButton = "Try again";
                    c.OtherButton = "Copy details";
                    c.LitRays = 2;
                    break;
                case AppState.Unsupported:
                    c.Heading = "This PC cannot run Karakos yet";
                    c.Text = "Virtualization is turned off in this PC's firmware settings. The PC maker's support page says how to turn it on. Then open KarakosSetup again.";
                    c.MainButton = "Open Microsoft's guide";
                    c.OtherButton = "Close";
                    c.LitRays = 0;
                    break;
                case AppState.Taken:
                    c.Heading = "Another Linux machine is called karakos";
                    c.Text = "This installer did not make it, so nothing was changed. Karakos needs that name. If you no longer need the other machine, remove it, then open KarakosSetup again.";
                    c.MainButton = "Close";
                    c.OtherButton = "";
                    c.LitRays = 0;
                    break;
                case AppState.Uninstall:
                    c.Heading = "Uninstall Karakos?";
                    c.Text = "This deletes the Karakos machine with its settings, its memory and its conversations. It cannot be undone. WSL, your Discord messages and your other files stay.";
                    c.MainButton = "Uninstall";
                    c.OtherButton = "Cancel";
                    c.Danger = true;
                    c.LitRays = 6;
                    break;
                case AppState.Removing:
                    c.Heading = "Uninstalling Karakos";
                    c.Text = "This takes a minute. Keep this window open.";
                    c.MainButton = "";
                    c.OtherButton = "";
                    c.LitRays = 6;
                    break;
                case AppState.Gone:
                    c.Heading = "Karakos is uninstalled";
                    c.Text = "You can now delete KarakosSetup.exe. The bot still exists in Discord; delete it on the Discord developer page if you no longer want it.";
                    c.MainButton = "Close";
                    c.OtherButton = "";
                    c.LitRays = 0;
                    break;
            }
            return c;
        }

        private static int Clamp(int value, int min, int max)
        {
            if (value < min) return min;
            if (value > max) return max;
            return value;
        }

        private static string GetString(Dictionary<string, object> dict, string key, string fallback)
        {
            if (dict.ContainsKey(key) && dict[key] != null)
            {
                return Convert.ToString(dict[key]);
            }
            return fallback;
        }

        private static bool GetBool(Dictionary<string, object> dict, string key, bool fallback)
        {
            if (dict.ContainsKey(key) && dict[key] != null)
            {
                if (dict[key] is bool)
                {
                    return (bool)dict[key];
                }
                bool parsed;
                if (bool.TryParse(Convert.ToString(dict[key]), out parsed))
                {
                    return parsed;
                }
            }
            return fallback;
        }

        private static int GetInt(Dictionary<string, object> dict, string key, int fallback)
        {
            if (dict.ContainsKey(key) && dict[key] != null)
            {
                int parsed;
                if (int.TryParse(Convert.ToString(dict[key]), out parsed))
                {
                    return parsed;
                }
            }
            return fallback;
        }

        private static Dictionary<string, object> GetDict(Dictionary<string, object> dict, string key)
        {
            if (dict.ContainsKey(key) && dict[key] is Dictionary<string, object>)
            {
                return (Dictionary<string, object>)dict[key];
            }
            return null;
        }
    }
}
