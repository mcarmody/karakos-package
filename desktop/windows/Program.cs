using System;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace KarakosSetup
{
    static class Program
    {
        private const string MutexName = @"Local\KarakosSetup.SingleInstance";
        private const string ActivateEventName = @"Local\KarakosSetup.Activate";

        [STAThread]
        static int Main(string[] args)
        {
            CliOptions opts = CliOptions.Parse(args);

            // Render mode runs without single-instance mutex so CI can capture states directly.
            if (!string.IsNullOrEmpty(opts.RenderState) && !string.IsNullOrEmpty(opts.RenderPath))
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                return RenderMode(opts);
            }

            bool createdNew;
            using (Mutex mutex = new Mutex(true, MutexName, out createdNew))
            {
                if (!createdNew)
                {
                    try
                    {
                        using (EventWaitHandle ev = EventWaitHandle.OpenExisting(ActivateEventName))
                        {
                            ev.Set();
                        }
                    }
                    catch
                    {
                    }
                    return 0;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                using (EventWaitHandle activateEvent = new EventWaitHandle(false, EventResetMode.AutoReset, ActivateEventName))
                {
                    ScriptRunner runner = new ScriptRunner();
                    if (opts.Tray)
                    {
                        using (TrayAppContext ctx = new TrayAppContext(runner, activateEvent))
                        {
                            Application.Run(ctx);
                        }
                        return 0;
                    }

                    MainForm form = new MainForm(runner, opts, activateEvent);
                    Application.Run(form);
                }
            }
            return 0;
        }

        private static int RenderMode(CliOptions opts)
        {
            float scale = opts.ScalePercent / 100f;
            if (opts.RenderState.Trim().ToLowerInvariant() == "all")
            {
                string dir = opts.RenderPath;
                if (!Directory.Exists(dir))
                {
                    Directory.CreateDirectory(dir);
                }
                for (int i = 0; i < Logic.AllRenderStateNames.Length; i++)
                {
                    string name = Logic.AllRenderStateNames[i];
                    AppState st;
                    if (!Logic.TryParseState(name, out st))
                    {
                        continue;
                    }
                    string outFile = Path.Combine(dir, name + ".png");
                    MainForm.RenderStateToPng(st, outFile, scale);
                }
                return 0;
            }

            AppState single;
            if (!Logic.TryParseState(opts.RenderState, out single))
            {
                Console.Error.WriteLine("Unknown state: " + opts.RenderState);
                return 2;
            }
            MainForm.RenderStateToPng(single, opts.RenderPath, scale);
            return 0;
        }
    }
}
