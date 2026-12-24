using System;
using System.Collections.Generic;

namespace KarakosSetup
{
    static class Tests
    {
        private static int _passed = 0;
        private static int _failed = 0;

        private static void Check(bool condition, string name, string detail)
        {
            if (condition)
            {
                _passed++;
                Console.WriteLine("PASS: " + name);
            }
            else
            {
                _failed++;
                Console.Error.WriteLine("FAIL: " + name + (string.IsNullOrEmpty(detail) ? "" : " (" + detail + ")"));
            }
        }

        private static void CheckEqual(string expected, string actual, string name)
        {
            Check(expected == actual, name, "expected=[" + expected + "] actual=[" + actual + "]");
        }

        private static void CheckEqualInt(int expected, int actual, string name)
        {
            Check(expected == actual, name, "expected=" + expected + " actual=" + actual);
        }

        static int Main()
        {
            TestQuoting();
            TestProgressParsing();
            TestStatusParsingAndState();
            TestExitCodes();
            TestFormLimits();
            TestWslConfigPreview();
            TestProgressTracker();
            TestConfirmAndTray();
            TestCopyCoverage();
            TestSanitize();
            TestCliOptions();

            Console.WriteLine("");
            Console.WriteLine("Tests: " + _passed + " passed, " + _failed + " failed");
            return _failed == 0 ? 0 : 1;
        }

        static void TestQuoting()
        {
            CheckEqual("plain", Logic.QuoteArgument("plain"), "quote plain");
            CheckEqual("\"\"", Logic.QuoteArgument(""), "quote empty");
            CheckEqual("\"two words\"", Logic.QuoteArgument("two words"), "quote spaces");
            CheckEqual("\"a\\\"b\"", Logic.QuoteArgument("a\"b"), "quote embedded quote");
            CheckEqual("\"C:\\path with spaces\\\\\"", Logic.QuoteArgument("C:\\path with spaces\\"), "quote trailing backslash");
            CheckEqual(
                "-NoProfile -File \"C:\\Program Files\\Karakos\\karakos-vm.ps1\"",
                Logic.BuildArgumentString(new string[] { "-NoProfile", "-File", "C:\\Program Files\\Karakos\\karakos-vm.ps1" }),
                "build argument string");
        }

        static void TestProgressParsing()
        {
            ProgressEvent ev = Logic.ParseProgressLine("{\"step\":\"download\",\"status\":\"running\",\"text\":\"Downloading Ubuntu\",\"percent\":46}");
            Check(ev != null, "parse progress non-null", "");
            CheckEqual("download", ev.Step, "progress step");
            CheckEqual("running", ev.Status, "progress status");
            CheckEqual("Downloading Ubuntu", ev.Text, "progress text");
            Check(ev.Percent.HasValue && ev.Percent.Value == 46, "progress percent", "");

            ProgressEvent evNull = Logic.ParseProgressLine("{\"step\":\"verify\",\"status\":\"running\",\"text\":\"Checking\",\"percent\":null}");
            Check(evNull != null && !evNull.Percent.HasValue, "progress null percent", "");

            Check(Logic.ParseProgressLine("not json") == null, "ignore non-json line", "");
            Check(Logic.ParseProgressLine("") == null, "ignore blank line", "");
        }

        static void TestStatusParsingAndState()
        {
            string json = "{\"state\":\"absent\",\"setup_done\":false,\"dashboard_url\":\"\",\"version\":\"2.5.0\",\"defaults\":{\"memory\":4,\"disk\":30,\"cpus\":2},\"host\":{\"memory\":16,\"disk_free\":212,\"cpus\":8}}";
            StatusInfo st = Logic.ParseStatusJson(json);
            CheckEqual("absent", st.State, "status state");
            Check(!st.SetupDone, "status setup_done false", "");
            CheckEqualInt(16, st.HostMemory, "status host memory");
            CheckEqualInt(212, st.HostDiskFree, "status host disk");
            CheckEqualInt(8, st.HostCpus, "status host cpus");

            Check(Logic.StatusToState(st, false, false) == AppState.Size, "absent -> size", "");
            Check(Logic.StatusToState(st, true, false) == AppState.Resumed, "resume -> resumed", "");
            Check(Logic.StatusToState(st, false, true) == AppState.Uninstall, "uninstall -> uninstall", "");

            Check(st.WslInstalled, "wsl assumed when the script does not say", "");
            Check(!Logic.ParseStatusJson("{\"state\":\"absent\",\"wsl_installed\":false}").WslInstalled, "wsl missing", "");
            Check(Logic.ParseStatusJson("not json") == null, "unreadable status is null", "");
            Check(Logic.ParseStatusJson("") == null, "empty status is null", "");
            CheckEqualInt(0, new StatusInfo().HostMemory, "no invented memory");
            Check(Logic.ParseStatusJson("\uFEFF" + json) != null, "status with a byte order mark", "");

            StatusInfo stopped = new StatusInfo();
            stopped.State = "stopped";
            Check(Logic.StatusToState(stopped, false, false) == AppState.Starting, "stopped -> starting", "");

            StatusInfo runningNotSetup = new StatusInfo();
            runningNotSetup.State = "running";
            runningNotSetup.SetupDone = false;
            Check(Logic.StatusToState(runningNotSetup, false, false) == AppState.Browser, "setup incomplete -> browser", "");

            StatusInfo runningDone = new StatusInfo();
            runningDone.State = "running";
            runningDone.SetupDone = true;
            Check(Logic.StatusToState(runningDone, false, false) == AppState.Done, "setup done -> done", "");
        }

        static void TestExitCodes()
        {
            Check(Logic.ExitCodeToState(0, "create", "done") == AppState.Browser, "exit 0 -> browser", "");
            Check(Logic.ExitCodeToState(3, "restart", "needs restart") == AppState.Restart, "exit 3 -> restart", "");
            Check(Logic.ExitCodeToState(4, "check", "Virtualization is turned off") == AppState.Unsupported, "exit 4 check -> unsupported", "");
            Check(Logic.ExitCodeToState(4, "taken", "Another Linux machine is called 'karakos'") == AppState.Taken, "exit 4 taken -> taken", "");
            Check(Logic.ExitCodeToState(1, "import", "failed") == AppState.Failed, "exit 1 -> failed", "");
            Check(Logic.ExitCodeToState(5, "download", "checksum mismatch") == AppState.Failed, "exit 5 -> failed", "");
        }

        static void TestFormLimits()
        {
            StatusInfo st = new StatusInfo();
            st.HostMemory = 16;
            st.HostDiskFree = 212;
            st.HostCpus = 8;
            st.DefaultsMemory = 4;
            st.DefaultsDisk = 30;
            st.DefaultsCpus = 2;
            FormLimits lim = Logic.ComputeFormLimits(st);
            CheckEqualInt(3, lim.MemoryMin, "mem min");
            CheckEqualInt(12, lim.MemoryMax, "mem max 75pct");
            CheckEqualInt(4, lim.MemoryDefault, "mem default");
            CheckEqualInt(20, lim.DiskMin, "disk min");
            CheckEqualInt(202, lim.DiskMax, "disk max free-10");
            CheckEqualInt(30, lim.DiskDefault, "disk default");
            CheckEqualInt(1, lim.CpusMin, "cpus min");
            CheckEqualInt(8, lim.CpusMax, "cpus max");
            CheckEqualInt(2, lim.CpusDefault, "cpus default");

            StatusInfo tiny = new StatusInfo();
            tiny.HostMemory = 4;
            tiny.HostDiskFree = 25;
            tiny.HostCpus = 1;
            tiny.DefaultsMemory = 4;
            tiny.DefaultsDisk = 30;
            tiny.DefaultsCpus = 2;
            FormLimits tinyLim = Logic.ComputeFormLimits(tiny);
            CheckEqualInt(3, tinyLim.MemoryMax, "tiny mem max clamped to min 3");
            CheckEqualInt(3, tinyLim.MemoryDefault, "tiny mem default clamped");
            CheckEqualInt(20, tinyLim.DiskMax, "tiny disk max clamped to 20");
            CheckEqualInt(20, tinyLim.DiskDefault, "tiny disk default clamped");
            CheckEqualInt(1, tinyLim.CpusDefault, "tiny cpus default clamped");
        }

        static void TestWslConfigPreview()
        {
            CheckEqual("", Logic.BuildWslConfigPreview(false, 6, 2, false), "wslconfig empty");
            CheckEqual("[wsl2]\nmemory=6GB\nprocessors=2", Logic.BuildWslConfigPreview(true, 6, 2, false), "wslconfig limit only");
            CheckEqual("[wsl2]\nnetworkingMode=mirrored", Logic.BuildWslConfigPreview(false, 6, 2, true), "wslconfig lan only");
            CheckEqual("[wsl2]\nmemory=6GB\nprocessors=2\nnetworkingMode=mirrored", Logic.BuildWslConfigPreview(true, 6, 2, true), "wslconfig both");
        }

        static void TestProgressTracker()
        {
            ProgressTracker tr = new ProgressTracker();
            tr.Record(new ProgressEvent { Step = "s1", Status = "done", Text = "One", Percent = 10 });
            tr.Record(new ProgressEvent { Step = "s2", Status = "done", Text = "Two", Percent = 20 });
            tr.Record(new ProgressEvent { Step = "s3", Status = "running", Text = "Three", Percent = 30 });
            tr.Record(new ProgressEvent { Step = "s3", Status = "done", Text = "Three done", Percent = 40 });
            tr.Record(new ProgressEvent { Step = "s4", Status = "running", Text = "Four", Percent = null });

            List<ProgressStep> vis = tr.GetVisibleSteps();
            CheckEqualInt(3, vis.Count, "visible steps capped at 3");
            CheckEqual("s2", vis[0].Step, "visible step 0");
            CheckEqual("s3", vis[1].Step, "visible step 1");
            CheckEqual("done", vis[1].Status, "updated step status");
            CheckEqual("s4", vis[2].Step, "visible step 2");
            Check(!tr.LastPercent.HasValue, "null percent clears last percent", "");
            tr.Record(new ProgressEvent { Step = "s4", Status = "failed", Text = "It broke", Percent = null });
            tr.RecordRawLine("raw detail");
            CheckEqual("It broke", tr.FailedText, "the failed step's sentence is kept");
            CheckEqual("raw detail", tr.GetLastLine(), "last line is the raw one");
            tr.Restart();
            CheckEqual("", tr.FailedText, "restart clears the failure");
            CheckEqualInt(0, tr.GetVisibleSteps().Count, "restart clears the steps");
            Check(tr.GetDetailsText().Contains("raw detail"), "restart keeps the details", "");
        }

        static void TestConfirmAndTray()
        {
            Check(Logic.ConfirmMatches("karakos"), "confirm exact", "");
            Check(Logic.ConfirmMatches("  KARAKOS  "), "confirm trimmed uppercase", "");
            Check(!Logic.ConfirmMatches("karako"), "confirm short fails", "");
            Check(!Logic.ConfirmMatches(""), "confirm empty fails", "");

            StatusInfo st = new StatusInfo();
            st.State = "running";
            st.SetupDone = true;
            Check(Logic.ResolveTrayState(st, 0) == TrayState.Running, "tray running", "");
            Check(Logic.ResolveTrayState(st, 29) == TrayState.Running, "tray running at 29s", "");
            Check(Logic.ResolveTrayState(st, 30) == TrayState.Trouble, "tray trouble at 30s", "");

            st.SetupDone = false;
            Check(Logic.ResolveTrayState(st, 0) == TrayState.Setup, "tray setup", "");
            st.State = "stopped";
            Check(Logic.ResolveTrayState(st, 0) == TrayState.Stopped, "tray stopped", "");
            st.State = "starting";
            Check(Logic.ResolveTrayState(st, 0) == TrayState.Starting, "tray starting", "");

            TrayMenuSpec runMenu = Logic.GetTrayMenuSpec(TrayState.Running);
            CheckEqual("Karakos is running", runMenu.Header, "tray running header");
            CheckEqual("Open dashboard", runMenu.BoldAction, "tray running bold");
            Check(runMenu.Items.Contains("Close this icon"), "tray has close item", "");
        }

        static void TestCopyCoverage()
        {
            for (int i = 0; i < Logic.AllRenderStateNames.Length; i++)
            {
                string name = Logic.AllRenderStateNames[i];
                AppState st;
                Check(Logic.TryParseState(name, out st), "parse state " + name, "");
                StateCopy c = Logic.GetCopy(st);
                Check(!string.IsNullOrEmpty(c.Heading), "heading present for " + name, "");
                Check(!string.IsNullOrEmpty(c.Text), "text present for " + name, "");
                Check(c.LitRays >= 0 && c.LitRays <= 6, "lit rays in range for " + name, "");
            }
        }

        static void TestSanitize()
        {
            string s = Logic.SanitizeDetailLine("GET http://127.0.0.1:8790/?token=abc123 password=xyz");
            Check(!s.Contains("abc123") && !s.Contains("xyz"), "sanitize removes secrets", s);
        }

        static void TestCliOptions()
        {
            CliOptions o = CliOptions.Parse(new string[] { "--resume", "--tray", "--uninstall", "--state", "size", "--render", "out.png", "--scale", "150" });
            Check(o.Resume && o.Tray && o.Uninstall, "cli flags parsed", "");
            CheckEqual("size", o.RenderState, "cli state");
            CheckEqual("out.png", o.RenderPath, "cli render path");
            CheckEqualInt(150, o.ScalePercent, "cli scale");

            CliOptions r = new CliOptions();
            r.Disk = 40;
            r.Memory = 6;
            r.Cpus = 2;
            r.Lan = true;
            r.Yes = true;
            CheckEqual("--resume --disk 40 --memory 6 --cpus 2 --lan --yes", r.ToResumeArguments(), "resume arguments");
            CliOptions back = CliOptions.Parse(r.ToResumeArguments().Split(' '));
            CheckEqual("create -Gui -ProgressJson -Disk 40 -Memory 6 -Cpus 2 -Lan -Yes -Resumed",
                string.Join(" ", back.ToCreateArguments().ToArray()), "the choices come back after the restart");
            CheckEqualInt(0, CliOptions.Parse(new string[] { "--disk", "x;y" }).Disk, "a bad number is ignored");
            Check(Logic.IsWebAddress("http://127.0.0.1:3000/"), "web address", "");
            Check(!Logic.IsWebAddress("calc.exe") && !Logic.IsWebAddress("file:///c:/x") && !Logic.IsWebAddress(null), "not a web address", "");
        }
    }
}
