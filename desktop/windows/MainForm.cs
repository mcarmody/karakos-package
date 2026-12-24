using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace KarakosSetup
{
    public class MainForm : Form
    {
        private const string RunKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string RunValueName = "Karakos";
        private const string RunOnceKeyPath = @"Software\Microsoft\Windows\CurrentVersion\RunOnce";
        private const string RunOnceValueName = "KarakosSetupResume";
        private const uint BCM_SETSHIELD = 0x160C;
        private const int BaseWidth = 560;
        private const int TallHeight = 440;
        private const int ShortHeight = 328;
        private const int BandHeight = 72;
        private const int StripHeight = 56;
        private const int DetailsGrow = 160;

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        private static extern IntPtr SendMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        private const int WM_DPICHANGED = 0x02E0;

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern uint GetDpiForWindow(IntPtr hWnd);

        // True when the machine exists as the window closes: then the icon by the clock stays.
        public bool MachineExists { get; private set; }
        public bool Uninstalled { get; private set; }

        private readonly ScriptRunner _runner;
        private readonly CliOptions _options;
        private readonly ProgressTracker _tracker;
        private readonly System.Windows.Forms.Timer _animTimer;
        private readonly System.Windows.Forms.Timer _pollTimer;

        private AppState _state;
        private StatusInfo _status;
        private FormLimits _limits;
        private bool _detailsOpen;
        private bool _installRunning;
        private bool _useMemoryLimit;
        private bool _useLan;
        private bool _approved;
        private int _selectedMemory;
        private int _selectedCpus;
        private int _selectedDisk;
        private string _pendingWslConfig;
        private string _failureNote;
        private float _busyPhase;
        private float _animTick;
        private float _scale;
        private bool _renderOnly;
        private Thread _workerThread;
        private string _failureHeading;
        private string _failureBody;
        private MethodInvoker _retry;
        private volatile bool _disposing;

        private Panel _bandPanel;
        private Panel _contentPanel;
        private Panel _stripPanel;
        private Label _headingLabel;
        private Label _textLabel;
        private Button _mainButton;
        private Button _otherButton;
        private Button _detailsButton;
        private TextBox _detailsBox;
        private TextBox _confirmBox;
        private NumericUpDown _memUpDown;
        private NumericUpDown _cpuUpDown;
        private NumericUpDown _diskUpDown;
        private RadioButton _radAuto;
        private RadioButton _radLimit;
        private CheckBox _chkLan;
        private ProgressBar _progressBar;
        private Label _stepLabel0;
        private Label _stepLabel1;
        private Label _stepLabel2;
        private Label _waitLabel;
        private Icon _appIcon;

        public MainForm(ScriptRunner runner, CliOptions options) : this(runner, options, 0f)
        {
        }

        // A scale above zero draws pictures only: no status, no timers.
        private MainForm(ScriptRunner runner, CliOptions options, float renderScale)
        {
            _runner = runner;
            _options = options ?? new CliOptions();
            _tracker = new ProgressTracker();
            _status = new StatusInfo();
            _renderOnly = renderScale > 0f;
            _pendingWslConfig = "";
            _failureNote = "";
            _failureHeading = "";
            _failureBody = "";
            ApplyLimits();

            _animTimer = new System.Windows.Forms.Timer();
            _animTimer.Interval = 50;
            _animTimer.Tick += OnAnimTick;

            _pollTimer = new System.Windows.Forms.Timer();
            _pollTimer.Interval = 3000;
            _pollTimer.Tick += OnPollTick;

            AutoScaleMode = AutoScaleMode.None;
            _scale = _renderOnly ? renderScale : WindowScale();
            InitializeChrome();
            if (!_renderOnly)
            {
                FormClosing += OnMainFormClosing;
            }
        }

        // Every size and font here is multiplied by this, so the window looks the same at 100, 150 and 200 percent.
        private float WindowScale()
        {
            try
            {
                uint dpi = GetDpiForWindow(Handle);
                if (dpi > 0)
                {
                    return dpi / 96f;
                }
            }
            catch (EntryPointNotFoundException)
            {
            }
            using (Graphics g = CreateGraphics())
            {
                return g.DpiX / 96f;
            }
        }

        private Font F(string family, float points)
        {
            return new Font(family, points * 96f / 72f * _scale, FontStyle.Regular, GraphicsUnit.Pixel);
        }

        protected override void WndProc(ref Message m)
        {
            base.WndProc(ref m);
            if (m.Msg == WM_DPICHANGED && !_renderOnly && _bandPanel != null)
            {
                float next = ((int)(m.WParam.ToInt64() & 0xFFFF)) / 96f;
                if (next > 0f && Math.Abs(next - _scale) > 0.01f)
                {
                    _scale = next;
                    string typed = _confirmBox != null ? _confirmBox.Text : "";
                    Font = F("Segoe UI", 9f);
                    _bandPanel.Height = S(BandHeight);
                    _stripPanel.Height = S(StripHeight);
                    SetState(_state);
                    if (_confirmBox != null)
                    {
                        _confirmBox.Text = typed;
                    }
                }
            }
        }

        private void ApplyLimits()
        {
            _limits = Logic.ComputeFormLimits(_status);
            _selectedDisk = _limits.DiskDefault;
            _selectedCpus = _limits.CpusDefault;
            _selectedMemory = Math.Max(_limits.MemoryMin, Math.Min(_limits.MemoryMax, 6));
        }

        private void InitializeChrome()
        {
            Text = "Karakos";
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = SystemColors.Window;
            ForeColor = SystemColors.ControlText;
            Font = F("Segoe UI", 9f);
            ClientSize = new Size(S(BaseWidth), S(TallHeight));
            DoubleBuffered = true;

            try
            {
                _appIcon = Brand.CreateAppIcon(32);
                Icon = _appIcon;
            }
            catch
            {
            }

            _bandPanel = new DoubleBufferedPanel();
            _bandPanel.Dock = DockStyle.Top;
            _bandPanel.Height = S(BandHeight);
            _bandPanel.Paint += OnBandPaint;

            _stripPanel = new DoubleBufferedPanel();
            _stripPanel.Dock = DockStyle.Bottom;
            _stripPanel.Height = S(StripHeight);
            _stripPanel.BackColor = SystemColors.Control;
            _stripPanel.Paint += OnStripPaint;

            _contentPanel = new Panel();
            _contentPanel.Dock = DockStyle.Fill;
            _contentPanel.BackColor = SystemColors.Window;

            Controls.Add(_contentPanel);
            Controls.Add(_stripPanel);
            Controls.Add(_bandPanel);
        }

        private int S(int px)
        {
            return (int)Math.Round(px * _scale);
        }

        // Looks first and shows the window after that, so it never opens with the wrong page.
        public void Begin()
        {
            IntPtr unused = Handle;   // BeginInvoke needs it before the window is shown
            if (_options.Uninstall)
            {
                MachineExists = true;
                ShowState(AppState.Uninstall);
                return;
            }
            Look();
        }

        private void ShowState(AppState state)
        {
            SetState(state);
            BringUp();
        }

        public void BringUp()
        {
            if (WindowState == FormWindowState.Minimized)
            {
                WindowState = FormWindowState.Normal;
            }
            Show();
            BringToFront();
            Activate();
            SetForegroundWindow(Handle);
        }

        private void Look()
        {
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunStatus();
                StatusInfo st = res.ExitCode == 0 ? Logic.ParseStatusJson(res.StdOut) : null;
                SafeInvoke(delegate { OnLooked(st, res); });
            });
        }

        private void OnLooked(StatusInfo st, ScriptResult res)
        {
            if (st == null)
            {
                Fail("Karakos could not start",
                    "Windows did not answer what this PC has. Try again; if it happens again, restart the PC.",
                    LastLineOf(res), Look);
                return;
            }
            _status = st;
            ApplyLimits();
            MachineExists = st.State != "absent";

            if (_options.Resume)
            {
                if (_options.Disk > 0) { _selectedDisk = _options.Disk; }
                _tracker.Seed("wsl", "done", "WSL is ready");
                _tracker.Seed("download", "running", "Downloading Ubuntu");
                ShowState(AppState.Resumed);
                StartCreate();
                return;
            }

            AppState target = Logic.StatusToState(st, false, false);
            if (target == AppState.Starting)
            {
                StartMachine();
            }
            else if (target == AppState.Done)
            {
                EnsureStartAtSignIn();
                OpenUrl(st.DashboardUrl);
                Close();
            }
            else if (target == AppState.Browser)
            {
                // Also the way on when the installation stopped inside the machine.
                OpenSetup();
            }
            else
            {
                ShowState(target);
            }
        }

        private static string LastLineOf(ScriptResult res)
        {
            string text = ((res.StdErr ?? "").Trim().Length > 0 ? res.StdErr : res.StdOut) ?? "";
            string[] lines = text.Trim().Split('\n');
            return Logic.SanitizeDetailLine(lines[lines.Length - 1].Trim());
        }

        private void Fail(string heading, string body, string note, MethodInvoker retry)
        {
            _failureHeading = heading;
            _failureBody = body;
            _failureNote = note ?? "";
            _retry = retry;
            _tracker.RecordRawLine(_failureNote);
            ShowState(AppState.Failed);
        }

        // Only a running machine can say whether its setup is done, so a stopped one starts first.
        private void StartMachine()
        {
            ShowState(AppState.Starting);
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunAndCapture(new string[] { "start" });
                SafeInvoke(delegate
                {
                    if (res.ExitCode == 0)
                    {
                        Look();
                    }
                    else
                    {
                        Fail("Karakos did not start", "Its Linux machine is there, but it did not start. Try again; if it happens again, restart the PC.",
                            LastLineOf(res), StartMachine);
                    }
                });
            });
        }

        private void OpenSetup()
        {
            EnsureStartAtSignIn();
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunAndCapture(new string[] { "setup-url" });
                string url = (res.StdOut ?? "").Trim();
                SafeInvoke(delegate
                {
                    if (res.ExitCode == 0 && Logic.IsWebAddress(url))
                    {
                        OpenUrl(url);
                        if (_state != AppState.Browser || !Visible)
                        {
                            ShowState(AppState.Browser);
                        }
                        _pollTimer.Start();
                    }
                    else
                    {
                        // The machine is there without a setup page: the installation stopped on the way, and create goes on.
                        Fail("The setup page does not answer",
                            "Karakos may have stopped before it was ready. Try again: finished steps are kept.",
                            LastLineOf(res), StartCreate);
                    }
                });
            });
        }

        private void SafeInvoke(MethodInvoker action)
        {
            if (_disposing || IsDisposed)
            {
                return;
            }
            try
            {
                if (InvokeRequired)
                {
                    BeginInvoke(action);
                }
                else
                {
                    action();
                }
            }
            catch
            {
            }
        }

        private void OnBandPaint(object sender, PaintEventArgs e)
        {
            StateCopy copy = Logic.GetCopy(_state);
            bool hc = SystemInformation.HighContrast;
            bool rm = Brand.IsReducedMotion();
            Brand.DrawBand(e.Graphics, _bandPanel.ClientRectangle, copy.LitRays, copy.Busy, _busyPhase, hc, rm, _scale);
        }

        private void OnStripPaint(object sender, PaintEventArgs e)
        {
            Color lineColor = SystemInformation.HighContrast ? SystemColors.WindowText : SystemColors.ControlLight;
            using (Pen pen = new Pen(lineColor, 1f))
            {
                e.Graphics.DrawLine(pen, 0, 0, _stripPanel.Width, 0);
            }
        }

        private void OnAnimTick(object sender, EventArgs e)
        {
            _animTick += 0.05f;
            float period = 2.2f;
            float phase = (float)(0.5 - 0.5 * Math.Cos((_animTick / period) * Math.PI * 2.0));
            _busyPhase = phase;
            _bandPanel.Invalidate();
        }

        private void OnPollTick(object sender, EventArgs e)
        {
            if (_state != AppState.Browser)
            {
                _pollTimer.Stop();
                return;
            }
            // One question at a time: each one starts a PowerShell.
            _pollTimer.Stop();
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                StatusInfo st = FetchStatus();
                SafeInvoke(delegate
                {
                    if (_state != AppState.Browser)
                    {
                        return;
                    }
                    if (st != null && st.SetupDone)
                    {
                        _status = st;
                        EnsureStartAtSignIn();
                        ShowState(AppState.Done);
                    }
                    else
                    {
                        _pollTimer.Start();
                    }
                });
            });
        }

        private void OnMainFormClosing(object sender, FormClosingEventArgs e)
        {
            if (_installRunning && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                ShowCancelDialog();
                return;
            }
            _disposing = true;
            _animTimer.Stop();
            _pollTimer.Stop();
        }

        private StatusInfo FetchStatus()
        {
            ScriptResult res = _runner.RunStatus();
            return res.ExitCode == 0 ? Logic.ParseStatusJson(res.StdOut) : null;
        }

        public static void OpenUrl(string url)
        {
            if (!Logic.IsWebAddress(url))
            {
                return;
            }
            try
            {
                Process.Start(url.Trim());
            }
            catch
            {
            }
        }

        private void EnsureStartAtSignIn()
        {
            MachineExists = true;
            string exe = _runner.EnsureExeInstalled();
            SetRegistryValue(RunKeyPath, RunValueName, "\"" + exe + "\" --tray");
        }

        // After the restart Windows opens the window once, with the same choices.
        private void RegisterResume()
        {
            string exe = _runner.EnsureExeInstalled();
            SetRegistryValue(RunOnceKeyPath, RunOnceValueName, "\"" + exe + "\" " + CurrentChoices().ToResumeArguments());
        }

        private static void SetRegistryValue(string path, string name, string value)
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(path))
                {
                    if (key != null)
                    {
                        key.SetValue(name, value);
                    }
                }
            }
            catch
            {
            }
        }

        public static void RemoveStartAtSignIn()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunKeyPath, true))
                {
                    if (key != null)
                    {
                        key.DeleteValue(RunValueName, false);
                    }
                }
            }
            catch
            {
            }
        }

        public void SetState(AppState state)
        {
            _state = state;
            StateCopy copy = Logic.GetCopy(state);

            if (state == AppState.Limit)
            {
                _useMemoryLimit = true;
            }
            else if (state == AppState.Size)
            {
                _useMemoryLimit = false;
            }

            bool showBand = (state != AppState.Cancel);
            _bandPanel.Visible = showBand;

            int baseW = (state == AppState.Cancel) ? 360 : BaseWidth;
            int baseH = (state == AppState.Cancel) ? 168 : (copy.Tall ? TallHeight : ShortHeight);
            if (_detailsOpen && copy.HasDetails)
            {
                baseH += DetailsGrow;
            }
            else
            {
                _detailsOpen = false;
            }
            ClientSize = new Size(S(baseW), S(baseH));

            if (!_renderOnly && copy.Busy && !Brand.IsReducedMotion())
            {
                _animTimer.Start();
            }
            else
            {
                _animTimer.Stop();
            }

            BuildContent(state, copy);
            BuildStrip(state, copy);
            _bandPanel.Invalidate();
            _stripPanel.Invalidate();
        }

        private void BuildContent(AppState state, StateCopy copy)
        {
            _contentPanel.SuspendLayout();
            _contentPanel.Controls.Clear();
            _detailsBox = null;
            _confirmBox = null;
            _progressBar = null;
            _stepLabel0 = null;
            _stepLabel1 = null;
            _stepLabel2 = null;
            _waitLabel = null;

            int padX = S(24);
            int padTop = S(18);
            int innerW = ClientSize.Width - (padX * 2);
            int y = padTop;

            _headingLabel = new Label();
            bool ownFailure = state == AppState.Failed && !_renderOnly;
            _headingLabel.Text = ownFailure && _failureHeading.Length > 0 ? _failureHeading : copy.Heading;
            _headingLabel.Font = F("Segoe UI Semibold", state == AppState.Cancel ? 11.5f : 14f);
            _headingLabel.ForeColor = SystemColors.ControlText;
            _headingLabel.Location = new Point(padX, y);
            _headingLabel.Size = new Size(innerW, S(state == AppState.Cancel ? 24 : 28));
            _contentPanel.Controls.Add(_headingLabel);
            y += _headingLabel.Height + S(4);

            string bodyText = copy.Text;
            if ((ownFailure || (state == AppState.Unsupported && !_renderOnly)) && _failureBody.Length > 0)
            {
                bodyText = _failureBody;
            }
            _textLabel = new Label();
            _textLabel.Text = bodyText;
            _textLabel.Font = F("Segoe UI", 9f);
            _textLabel.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
            _textLabel.Location = new Point(padX, y);
            int textH = MeasureWrappedHeight(bodyText, _textLabel.Font, innerW);
            _textLabel.Size = new Size(innerW, Math.Max(S(20), textH));
            _contentPanel.Controls.Add(_textLabel);
            y += _textLabel.Height + S(14);

            if (state == AppState.Size || state == AppState.Limit)
            {
                BuildSizeForm(padX, y, innerW);
            }
            else if (state == AppState.WslConfig)
            {
                string preview = _pendingWslConfig;
                if (string.IsNullOrEmpty(preview))
                {
                    preview = Logic.BuildWslConfigPreview(true, 6, 2, false);
                }
                TextBox codeBox = new TextBox();
                codeBox.Multiline = true;
                codeBox.TabStop = false;
                codeBox.ReadOnly = true;
                codeBox.BorderStyle = BorderStyle.FixedSingle;
                codeBox.BackColor = SystemColors.Control;
                codeBox.ForeColor = SystemColors.ControlText;
                codeBox.Font = F("Consolas", 9.5f);
                codeBox.Text = preview.Replace("\n", Environment.NewLine);
                codeBox.Location = new Point(padX, y);
                codeBox.Size = new Size(innerW, S(68));
                _contentPanel.Controls.Add(codeBox);
                y += codeBox.Height + S(6);

                Label tail = new Label();
                tail.Text = "The change starts the next time Linux restarts.";
                tail.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
                tail.Location = new Point(padX, y);
                tail.Size = new Size(innerW, S(20));
                _contentPanel.Controls.Add(tail);
            }
            else if (state == AppState.Starting)
            {
                _progressBar = new ProgressBar();
                _progressBar.Style = ProgressBarStyle.Marquee;
                _progressBar.Location = new Point(padX, y);
                _progressBar.Size = new Size(innerW, S(15));
                _contentPanel.Controls.Add(_progressBar);
            }
            else if (state == AppState.Progress || state == AppState.Resumed)
            {
                _progressBar = new ProgressBar();
                _progressBar.Location = new Point(padX, y);
                _progressBar.Size = new Size(innerW, S(15));
                if (_tracker.LastPercent.HasValue)
                {
                    _progressBar.Style = ProgressBarStyle.Continuous;
                    _progressBar.Value = Math.Max(0, Math.Min(100, _tracker.LastPercent.Value));
                }
                else
                {
                    _progressBar.Style = ProgressBarStyle.Marquee;
                }
                _contentPanel.Controls.Add(_progressBar);
                y += _progressBar.Height + S(14);

                _stepLabel0 = CreateStepLabel(padX, y, innerW); y += S(22);
                _stepLabel1 = CreateStepLabel(padX, y, innerW); y += S(22);
                _stepLabel2 = CreateStepLabel(padX, y, innerW); y += S(22);
                _contentPanel.Controls.Add(_stepLabel0);
                _contentPanel.Controls.Add(_stepLabel1);
                _contentPanel.Controls.Add(_stepLabel2);
                RefreshStepLabels();

                if (_detailsOpen)
                {
                    _detailsBox = new TextBox();
                    _detailsBox.Multiline = true;
                    _detailsBox.ReadOnly = true;
                    _detailsBox.ScrollBars = ScrollBars.Vertical;
                    _detailsBox.Font = F("Consolas", 8.5f);
                    _detailsBox.BackColor = SystemColors.Control;
                    _detailsBox.ForeColor = SystemColors.ControlText;
                    _detailsBox.Location = new Point(padX, y + S(10));
                    _detailsBox.Size = new Size(innerW, S(DetailsGrow - 18));
                    _detailsBox.TabStop = false;
                    _contentPanel.Controls.Add(_detailsBox);
                    RefreshDetails();
                }
            }
            else if (state == AppState.Browser)
            {
                _waitLabel = new Label();
                _waitLabel.Text = "\u25CB  Waiting for setup to finish";
                _waitLabel.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
                _waitLabel.Location = new Point(padX, y);
                _waitLabel.Size = new Size(innerW, S(22));
                _contentPanel.Controls.Add(_waitLabel);
            }
            else if (state == AppState.Removing)
            {
                _progressBar = new ProgressBar();
                _progressBar.Style = ProgressBarStyle.Marquee;
                _progressBar.Location = new Point(padX, y);
                _progressBar.Size = new Size(innerW, S(15));
                _contentPanel.Controls.Add(_progressBar);
                y += _progressBar.Height + S(14);

                _waitLabel = new Label();
                _waitLabel.Text = "\u25CB  Deleting the Karakos machine";
                _waitLabel.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
                _waitLabel.Location = new Point(padX, y);
                _waitLabel.Size = new Size(innerW, S(22));
                _contentPanel.Controls.Add(_waitLabel);
            }
            else if (state == AppState.Failed)
            {
                TextBox errBox = new TextBox();
                errBox.TabStop = false;
                errBox.Visible = _failureNote.Length > 0;
                errBox.ReadOnly = true;
                errBox.BorderStyle = BorderStyle.FixedSingle;
                errBox.BackColor = SystemColors.Control;
                errBox.ForeColor = SystemColors.ControlText;
                errBox.Font = F("Consolas", 8.5f);
                errBox.Text = _failureNote;
                errBox.Location = new Point(padX, y);
                errBox.Size = new Size(innerW, S(28));
                _contentPanel.Controls.Add(errBox);
            }
            else if (state == AppState.Uninstall)
            {
                Label lbl = new Label();
                lbl.Text = "Type karakos to confirm";
                lbl.ForeColor = SystemColors.ControlText;
                lbl.Location = new Point(padX, y);
                lbl.Size = new Size(innerW, S(20));
                _contentPanel.Controls.Add(lbl);
                y += S(22);

                _confirmBox = new TextBox();
                _confirmBox.Location = new Point(padX, y);
                _confirmBox.Size = new Size(S(220), S(24));
                _confirmBox.TextChanged += delegate
                {
                    if (_mainButton != null)
                    {
                        _mainButton.Enabled = Logic.ConfirmMatches(_confirmBox.Text);
                    }
                };
                _contentPanel.Controls.Add(_confirmBox);
            }

            _contentPanel.ResumeLayout();
        }

        private void BuildSizeForm(int padX, int y, int innerW)
        {
            Label memTitle = new Label();
            memTitle.Text = "Memory";
            memTitle.Font = F("Segoe UI Semibold", 9f);
            memTitle.Location = new Point(padX, y);
            memTitle.Size = new Size(innerW, S(18));
            _contentPanel.Controls.Add(memTitle);
            y += S(20);

            _radAuto = new RadioButton();
            _radAuto.Text = "Let Windows share memory as needed (recommended)";
            _radAuto.Checked = !_useMemoryLimit;
            _radAuto.Location = new Point(padX, y);
            _radAuto.Size = new Size(innerW, S(20));
            _radAuto.CheckedChanged += OnMemoryRadioChanged;
            _contentPanel.Controls.Add(_radAuto);
            y += S(22);

            _radLimit = new RadioButton();
            _radLimit.Text = "Set a limit";
            _radLimit.Checked = _useMemoryLimit;
            _radLimit.Location = new Point(padX, y);
            _radLimit.Size = new Size(innerW, S(20));
            _radLimit.CheckedChanged += OnMemoryRadioChanged;
            _contentPanel.Controls.Add(_radLimit);
            y += S(22);

            if (_useMemoryLimit)
            {
                _memUpDown = new NumericUpDown();
                _memUpDown.Minimum = _limits.MemoryMin;
                _memUpDown.Maximum = _limits.MemoryMax;
                _memUpDown.Value = Math.Max(_limits.MemoryMin, Math.Min(_limits.MemoryMax, _selectedMemory));
                _memUpDown.Location = new Point(padX + S(20), y);
                _memUpDown.Size = new Size(S(56), S(23));
                _memUpDown.ValueChanged += delegate { _selectedMemory = (int)_memUpDown.Value; };
                _contentPanel.Controls.Add(_memUpDown);

                Label gbLbl = new Label();
                gbLbl.Text = "GB of memory";
                gbLbl.Location = new Point(padX + S(82), y + S(3));
                gbLbl.Size = new Size(S(96), S(18));
                _contentPanel.Controls.Add(gbLbl);

                _cpuUpDown = new NumericUpDown();
                _cpuUpDown.Minimum = _limits.CpusMin;
                _cpuUpDown.Maximum = _limits.CpusMax;
                _cpuUpDown.Value = Math.Max(_limits.CpusMin, Math.Min(_limits.CpusMax, _selectedCpus));
                _cpuUpDown.Location = new Point(padX + S(184), y);
                _cpuUpDown.Size = new Size(S(52), S(23));
                _cpuUpDown.ValueChanged += delegate { _selectedCpus = (int)_cpuUpDown.Value; };
                _contentPanel.Controls.Add(_cpuUpDown);

                Label cpuLbl = new Label();
                cpuLbl.Text = "processors";
                cpuLbl.Location = new Point(padX + S(242), y + S(3));
                cpuLbl.Size = new Size(S(80), S(18));
                _contentPanel.Controls.Add(cpuLbl);
                y += S(28);
            }

            Label memHelp = new Label();
            memHelp.Text = _useMemoryLimit
                ? "The limit counts for every Linux app on this PC. You see the change before it is saved."
                : "Without a limit, Windows gives Linux up to half of this PC's " + (_status.HostMemory > 0 ? _status.HostMemory + " GB." : "memory.");
            memHelp.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
            memHelp.Location = new Point(padX, y);
            memHelp.Size = new Size(innerW, S(18));
            _contentPanel.Controls.Add(memHelp);
            y += S(26);

            Label diskTitle = new Label();
            diskTitle.Text = "Disk";
            diskTitle.Font = F("Segoe UI Semibold", 9f);
            diskTitle.Location = new Point(padX, y);
            diskTitle.Size = new Size(S(200), S(18));
            _contentPanel.Controls.Add(diskTitle);

            _diskUpDown = new NumericUpDown();
            _diskUpDown.Minimum = _limits.DiskMin;
            _diskUpDown.Maximum = _limits.DiskMax;
            _diskUpDown.Value = Math.Max(_limits.DiskMin, Math.Min(_limits.DiskMax, _selectedDisk));
            _diskUpDown.Location = new Point(padX + innerW - S(92), y + S(4));
            _diskUpDown.Size = new Size(S(62), S(23));
            _diskUpDown.ValueChanged += delegate { _selectedDisk = (int)_diskUpDown.Value; };
            _contentPanel.Controls.Add(_diskUpDown);

            Label diskUnit = new Label();
            diskUnit.Text = "GB";
            diskUnit.Location = new Point(padX + innerW - S(24), y + S(7));
            diskUnit.Size = new Size(S(24), S(18));
            _contentPanel.Controls.Add(diskUnit);
            y += S(19);

            Label diskHelp = new Label();
            diskHelp.Text = _status.HostDiskFree > 0 ? _status.HostDiskFree + " GB is free on C:." : "It takes this space only as it fills.";
            diskHelp.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
            diskHelp.Location = new Point(padX, y);
            diskHelp.Size = new Size(S(300), S(18));
            _contentPanel.Controls.Add(diskHelp);
            y += S(27);

            _chkLan = new CheckBox();
            _chkLan.Text = "Reach Karakos from other devices at home";
            _chkLan.Font = F("Segoe UI Semibold", 9f);
            _chkLan.Checked = _useLan;
            _chkLan.Location = new Point(padX, y);
            _chkLan.Size = new Size(innerW, S(20));
            _chkLan.CheckedChanged += delegate { _useLan = _chkLan.Checked; };
            _contentPanel.Controls.Add(_chkLan);
            y += S(20);

            Label lanHelp = new Label();
            lanHelp.Text = "Changes a network setting for every Linux app on this PC. You see it before it is saved.";
            lanHelp.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
            lanHelp.Location = new Point(padX + S(18), y);
            lanHelp.Size = new Size(innerW - S(18), S(18));
            _contentPanel.Controls.Add(lanHelp);
        }

        private void OnMemoryRadioChanged(object sender, EventArgs e)
        {
            bool nextLimit = (_radLimit != null && _radLimit.Checked);
            if (nextLimit != _useMemoryLimit)
            {
                _useMemoryLimit = nextLimit;
                SetState(_useMemoryLimit ? AppState.Limit : AppState.Size);
            }
        }

        private void RefreshDetails()
        {
            if (_detailsBox != null)
            {
                _detailsBox.Text = _tracker.GetDetailsText();
                _detailsBox.SelectionStart = _detailsBox.TextLength;
                _detailsBox.ScrollToCaret();
            }
        }

        private Label CreateStepLabel(int x, int y, int w)
        {
            Label lbl = new Label();
            lbl.Location = new Point(x, y);
            lbl.Size = new Size(w, S(20));
            lbl.ForeColor = SystemColors.ControlText;
            return lbl;
        }

        private void RefreshStepLabels()
        {
            Label[] labels = new Label[] { _stepLabel0, _stepLabel1, _stepLabel2 };
            List<ProgressStep> steps = _tracker.GetVisibleSteps();
            for (int i = 0; i < labels.Length; i++)
            {
                if (labels[i] == null)
                {
                    continue;
                }
                if (i < steps.Count)
                {
                    string prefix = steps[i].Status == "done" ? "\u2713  " : "\u25CB  ";
                    labels[i].Text = prefix + steps[i].Text;
                    labels[i].Visible = true;
                }
                else
                {
                    labels[i].Text = "";
                    labels[i].Visible = false;
                }
            }
        }

        private void BuildStrip(AppState state, StateCopy copy)
        {
            _stripPanel.SuspendLayout();
            _stripPanel.Controls.Clear();
            _mainButton = null;
            _otherButton = null;
            _detailsButton = null;
            AcceptButton = null;
            CancelButton = null;

            int btnH = S(28);
            int btnY = (_stripPanel.Height - btnH) / 2;
            int padX = S(24);
            int gap = S(8);
            int rightX = ClientSize.Width - padX;

            if (copy.HasDetails)
            {
                _detailsButton = new Button();
                _detailsButton.Text = _detailsOpen ? "\u25BE Hide details" : "\u25B8 Show details";
                _detailsButton.FlatStyle = FlatStyle.Flat;
                _detailsButton.FlatAppearance.BorderSize = 0;
                _detailsButton.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.HotTrack;
                _detailsButton.Location = new Point(padX - S(4), btnY);
                _detailsButton.Size = new Size(S(110), btnH);
                _detailsButton.Click += delegate
                {
                    _detailsOpen = !_detailsOpen;
                    SetState(_state);
                };
                _stripPanel.Controls.Add(_detailsButton);
            }

            if (!string.IsNullOrEmpty(copy.OtherButton))
            {
                int w = Math.Max(S(92), MeasureButtonWidth(copy.OtherButton));
                rightX -= w;
                _otherButton = new Button();
                _otherButton.Text = copy.OtherButton;
                _otherButton.Location = new Point(rightX, btnY);
                _otherButton.Size = new Size(w, btnH);
                _otherButton.Click += OnOtherClicked;
                _stripPanel.Controls.Add(_otherButton);
                CancelButton = _otherButton;
                rightX -= gap;
            }

            if (!string.IsNullOrEmpty(copy.MainButton))
            {
                int w = Math.Max(S(92), MeasureButtonWidth(copy.MainButton) + (copy.Shield ? S(22) : 0));
                rightX -= w;
                _mainButton = new Button();
                _mainButton.Text = copy.MainButton;
                _mainButton.Location = new Point(rightX, btnY);
                _mainButton.Size = new Size(w, btnH);
                if (copy.Danger)
                {
                    _mainButton.Enabled = false;
                }
                if (copy.Shield)
                {
                    _mainButton.FlatStyle = FlatStyle.System;
                    SendMessage(_mainButton.Handle, BCM_SETSHIELD, IntPtr.Zero, new IntPtr(1));
                }
                _mainButton.Click += OnMainClicked;
                _stripPanel.Controls.Add(_mainButton);
                AcceptButton = _mainButton;
            }

            if (_mainButton != null) { _mainButton.TabIndex = 0; }
            if (_otherButton != null) { _otherButton.TabIndex = 1; }
            if (_detailsButton != null) { _detailsButton.TabIndex = 2; }
            _stripPanel.ResumeLayout();
            // The key press goes to the main button, or to the field that has to be filled first.
            if (_confirmBox != null)
            {
                ActiveControl = _confirmBox;
            }
            else
            {
                ActiveControl = _mainButton ?? _otherButton;
            }
        }

        private int MeasureButtonWidth(string text)
        {
            Size sz = TextRenderer.MeasureText(text, Font);
            return sz.Width + S(28);
        }

        private int MeasureWrappedHeight(string text, Font font, int width)
        {
            Size sz = TextRenderer.MeasureText(text, font, new Size(width, 400), TextFormatFlags.WordBreak);
            return sz.Height + S(4);
        }

        private void OnMainClicked(object sender, EventArgs e)
        {
            if (_renderOnly)
            {
                return;
            }
            switch (_state)
            {
                case AppState.Size:
                case AppState.Limit:
                    string preview = Logic.BuildWslConfigPreview(_useMemoryLimit, _selectedMemory, _selectedCpus, _useLan);
                    if (!string.IsNullOrEmpty(preview))
                    {
                        _pendingWslConfig = preview;
                        SetState(AppState.WslConfig);
                    }
                    else
                    {
                        AskOrCreate();
                    }
                    break;
                case AppState.WslConfig:
                    _approved = true;
                    AskOrCreate();
                    break;
                case AppState.Admin:
                    // -Yes lets the script install WSL. Without a limit or the network box it changes nothing else.
                    _approved = true;
                    StartCreate();
                    break;
                case AppState.Restart:
                    try
                    {
                        Process.Start("shutdown.exe", "/r /t 0");
                    }
                    catch
                    {
                    }
                    Close();
                    break;
                case AppState.Cancel:
                    SetState(AppState.Progress);
                    break;
                case AppState.Browser:
                    OpenSetup();
                    break;
                case AppState.Done:
                    OpenUrl(_status.DashboardUrl);
                    Close();
                    break;
                case AppState.Failed:
                    MethodInvoker again = _retry ?? StartCreate;
                    again();
                    break;
                case AppState.Unsupported:
                    OpenUrl(Logic.MicrosoftWslGuideUrl);
                    break;
                case AppState.Taken:
                case AppState.Gone:
                    Close();
                    break;
                case AppState.Uninstall:
                    StartUninstall();
                    break;
            }
        }

        private void OnOtherClicked(object sender, EventArgs e)
        {
            if (_renderOnly)
            {
                return;
            }
            switch (_state)
            {
                case AppState.WslConfig:
                    _useMemoryLimit = false;
                    _useLan = false;
                    _pendingWslConfig = "";
                    _approved = false;
                    AskOrCreate();
                    break;
                case AppState.Progress:
                case AppState.Resumed:
                    ShowCancelDialog();
                    break;
                case AppState.Failed:
                    try
                    {
                        Clipboard.SetText(_tracker.GetDetailsText());
                    }
                    catch
                    {
                    }
                    break;
                default:
                    Close();
                    break;
            }
        }

        private void ShowCancelDialog()
        {
            using (Form dlg = new Form())
            {
                dlg.Text = "Karakos";
                dlg.FormBorderStyle = FormBorderStyle.FixedDialog;
                dlg.MaximizeBox = false;
                dlg.MinimizeBox = false;
                dlg.StartPosition = FormStartPosition.CenterParent;
                dlg.ClientSize = new Size(S(360), S(148));
                dlg.BackColor = SystemColors.Window;
                dlg.Font = Font;

                Label h = new Label();
                h.Text = "Stop installing?";
                h.Font = F("Segoe UI Semibold", 11.5f);
                h.Location = new Point(S(20), S(18));
                h.Size = new Size(S(320), S(24));
                dlg.Controls.Add(h);

                Label p = new Label();
                p.Text = "What is already downloaded stays, so the next try starts from here.";
                p.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
                p.Location = new Point(S(20), S(46));
                p.Size = new Size(S(320), S(38));
                dlg.Controls.Add(p);

                Panel bar = new Panel();
                bar.Dock = DockStyle.Bottom;
                bar.Height = S(50);
                bar.BackColor = SystemColors.Control;
                dlg.Controls.Add(bar);

                Button btnKeep = new Button();
                btnKeep.Text = "Keep installing";
                btnKeep.Size = new Size(S(108), S(28));
                btnKeep.Location = new Point(S(136), S(11));
                btnKeep.DialogResult = DialogResult.Cancel;
                bar.Controls.Add(btnKeep);

                Button btnStop = new Button();
                btnStop.Text = "Stop";
                btnStop.Size = new Size(S(92), S(28));
                btnStop.Location = new Point(S(252), S(11));
                btnStop.DialogResult = DialogResult.Yes;
                bar.Controls.Add(btnStop);

                dlg.AcceptButton = btnKeep;
                dlg.CancelButton = btnKeep;

                if (dlg.ShowDialog(this) == DialogResult.Yes && _installRunning)
                {
                    _installRunning = false;
                    _runner.KillCurrent();
                    Close();
                }
            }
        }

        private CliOptions CurrentChoices()
        {
            CliOptions c = new CliOptions();
            c.Resume = _options.Resume;
            c.Disk = _selectedDisk;
            if (_options.Resume)
            {
                c.Memory = _options.Memory;
                c.Cpus = _options.Cpus;
                c.Lan = _options.Lan;
                c.Yes = _options.Yes;
                return c;
            }
            if (_useMemoryLimit)
            {
                c.Memory = _selectedMemory;
                c.Cpus = _selectedCpus;
            }
            c.Lan = _useLan;
            c.Yes = _approved;
            return c;
        }

        // Windows asks for permission when WSL is missing; the window says first what for.
        private void AskOrCreate()
        {
            if (!_status.WslInstalled)
            {
                SetState(AppState.Admin);
            }
            else
            {
                StartCreate();
            }
        }

        private void StartCreate()
        {
            _installRunning = true;
            _failureNote = "";
            if (_state != AppState.Resumed)
            {
                _tracker.Restart();
                SetState(AppState.Progress);
            }

            RunWorker(CurrentChoices().ToCreateArguments(), delegate(int code, StatusInfo st)
            {
                _installRunning = false;
                if (code == 0)
                {
                    EnsureStartAtSignIn();
                    if (st != null && st.SetupDone)
                    {
                        _status = st;
                        ShowState(AppState.Done);
                    }
                    else
                    {
                        // The script has opened the setup page.
                        ShowState(AppState.Browser);
                        _pollTimer.Start();
                    }
                    return;
                }
                if (st != null)
                {
                    MachineExists = st.State != "absent";
                }
                AppState next = Logic.ExitCodeToState(code, _tracker.LastStep, _tracker.FailedText);
                _failureHeading = "";
                _failureBody = _tracker.FailedText.Length > 0 ? _tracker.FailedText : "Try again. Finished steps are kept.";
                if (next == AppState.Failed)
                {
                    Fail("", _failureBody, LastRawLine(), StartCreate);
                    return;
                }
                if (next == AppState.Restart)
                {
                    RegisterResume();
                }
                ShowState(next);
            });
        }

        private string LastRawLine()
        {
            string last = _tracker.GetLastLine();
            // The sentence above the box says it already.
            return last.EndsWith(_tracker.FailedText) && _tracker.FailedText.Length > 0 ? "" : last;
        }

        private void StartUninstall()
        {
            _tracker.Restart();
            SetState(AppState.Removing);
            List<string> args = new List<string>(new string[] { "uninstall", "-Yes", "-ProgressJson" });
            RunWorker(args, delegate(int code, StatusInfo st)
            {
                if (code == 0)
                {
                    RemoveStartAtSignIn();
                    MachineExists = false;
                    Uninstalled = true;
                    ShowState(AppState.Gone);
                }
                else
                {
                    Fail("Karakos is not uninstalled",
                        _tracker.FailedText.Length > 0 ? _tracker.FailedText : "Something stopped it. Try again.",
                        LastRawLine(), StartUninstall);
                }
            });
        }

        private void RunWorker(List<string> args, Action<int, StatusInfo> finished)
        {
            _workerThread = new Thread(delegate()
            {
                int code = _runner.RunStreaming(
                    args,
                    delegate(string line)
                    {
                        ProgressEvent ev = Logic.ParseProgressLine(line);
                        if (ev != null)
                        {
                            _tracker.Record(ev);
                        }
                        else
                        {
                            _tracker.RecordRawLine(line);
                        }
                        SafeInvoke(delegate { ShowProgress(ev); });
                    },
                    delegate(string errLine)
                    {
                        _tracker.RecordRawLine(errLine);
                    });
                StatusInfo st = args[0] == "create" ? FetchStatus() : null;
                SafeInvoke(delegate { finished(code, st); });
            });
            _workerThread.IsBackground = true;
            _workerThread.Start();
        }

        private void ShowProgress(ProgressEvent ev)
        {
            if (_state == AppState.Resumed && ev != null && ev.Step != "wsl" && ev.Step != "download" && ev.Step != "info")
            {
                SetState(AppState.Progress);
            }
            if (_state != AppState.Progress && _state != AppState.Resumed)
            {
                return;
            }
            if (_progressBar != null)
            {
                int? percent = _tracker.LastPercent;
                if (percent.HasValue)
                {
                    _progressBar.Style = ProgressBarStyle.Continuous;
                    _progressBar.Value = Math.Max(0, Math.Min(100, percent.Value));
                }
                else
                {
                    _progressBar.Style = ProgressBarStyle.Marquee;
                }
            }
            RefreshStepLabels();
            RefreshDetails();
        }

        public static void RenderStateToPng(AppState state, string outPath, float scale)
        {
            string dir = Path.GetDirectoryName(outPath);
            if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
            {
                Directory.CreateDirectory(dir);
            }

            MainForm form = new MainForm(new ScriptRunner(), new CliOptions(), scale > 0f ? scale : 1f);
            form._status = StatusInfo.Example();
            form.ApplyLimits();
            form._pendingWslConfig = "[wsl2]\nmemory=6GB\nprocessors=2";
            form._failureNote = "download: connection closed after 212 MB of 598 MB";

            if (state == AppState.Progress)
            {
                form._tracker.Seed("download", "done", "Karakos files downloaded and checked");
                form._tracker.Seed("import", "done", "Private Linux machine made");
                form._tracker.Record(new ProgressEvent { Step = "bootstrap", Status = "running", Text = "Installing the parts Karakos needs", Percent = 46 });
            }
            else if (state == AppState.Resumed)
            {
                form._tracker.Seed("wsl", "done", "WSL is ready");
                form._tracker.Record(new ProgressEvent { Step = "download", Status = "running", Text = "Downloading Ubuntu", Percent = 12 });
            }

            form.SetState(state);
            form.Show();
            Application.DoEvents();

            using (Bitmap bmp = new Bitmap(form.ClientSize.Width, form.ClientSize.Height, PixelFormat.Format32bppArgb))
            {
                // Part by part: the form itself would come with its title bar.
                foreach (Control part in new Control[] { form._contentPanel, form._stripPanel, form._bandPanel })
                {
                    if (part.Visible)
                    {
                        part.DrawToBitmap(bmp, part.Bounds);
                    }
                }
                bmp.Save(outPath, ImageFormat.Png);
            }

            form.Close();
            form.Dispose();
        }
    }

    internal class DoubleBufferedPanel : Panel
    {
        public DoubleBufferedPanel()
        {
            DoubleBuffered = true;
            ResizeRedraw = true;
        }
    }

    /// The whole app: one window at most, and the icon by the clock while a machine exists.
    public class AppShell : ApplicationContext
    {
        private readonly ScriptRunner _runner;
        private readonly EventWaitHandle _activateEvent;
        private readonly Control _ui;
        private readonly NotifyIcon _notifyIcon;
        private readonly System.Windows.Forms.Timer _pollTimer;
        private StatusInfo _status;
        private TrayState _trayState;
        private DateTime _silentSince;
        private DateTime _lastLook;
        private bool _looking;
        private bool _acting;
        private volatile bool _ended;
        private Icon _currentIcon;
        private MainForm _window;

        public AppShell(ScriptRunner runner, EventWaitHandle activateEvent, CliOptions options)
        {
            _runner = runner;
            _activateEvent = activateEvent;
            _status = new StatusInfo();
            _trayState = TrayState.Starting;
            _silentSince = DateTime.MinValue;
            _lastLook = DateTime.MinValue;

            // Answers from other threads come back through this control.
            _ui = new Control();
            IntPtr unused = _ui.Handle;

            _notifyIcon = new NotifyIcon();
            _notifyIcon.ContextMenuStrip = new ContextMenuStrip();
            _notifyIcon.ContextMenuStrip.Opening += delegate { FillMenu(); };
            _notifyIcon.MouseClick += OnMouseClick;
            _notifyIcon.DoubleClick += OnDoubleClick;
            FillMenu();
            UpdateTrayVisuals();

            _pollTimer = new System.Windows.Forms.Timer();
            _pollTimer.Interval = 15000;
            _pollTimer.Tick += delegate { Tick(); };

            Thread listener = new Thread(Listen);
            listener.IsBackground = true;
            listener.Start();

            if (options.Tray)
            {
                ShowTray();
            }
            else
            {
                OpenWindow(options);
            }
        }

        // A second start of the program sets the event and ends.
        private void Listen()
        {
            while (!_ended)
            {
                try
                {
                    if (_activateEvent.WaitOne(500))
                    {
                        Ui(delegate { OpenWindow(new CliOptions()); });
                    }
                }
                catch (ObjectDisposedException)
                {
                    return;
                }
            }
        }

        private void Ui(MethodInvoker action)
        {
            if (_ended)
            {
                return;
            }
            try
            {
                _ui.BeginInvoke(action);
            }
            catch (InvalidOperationException)
            {
            }
        }

        private void OpenWindow(CliOptions options)
        {
            if (_window != null && !_window.IsDisposed)
            {
                if (_window.Visible)
                {
                    _window.BringUp();
                }
                return;
            }
            MainForm form = new MainForm(_runner, options);
            _window = form;
            form.FormClosed += delegate
            {
                _window = null;
                if (form.MachineExists)
                {
                    ShowTray();
                }
                else
                {
                    if (form.Uninstalled)
                    {
                        _runner.RemoveInstallRootAfterExit();
                    }
                    ExitThread();
                }
            };
            form.Begin();
        }

        private void ShowTray()
        {
            _notifyIcon.Visible = true;
            _pollTimer.Start();
            Look();
        }

        private void OnMouseClick(object sender, MouseEventArgs e)
        {
            // Windows opens the menu for the right button by itself.
            if (e.Button == MouseButtons.Left)
            {
                MethodInfo mi = typeof(NotifyIcon).GetMethod("ShowContextMenu", BindingFlags.Instance | BindingFlags.NonPublic);
                if (mi != null)
                {
                    mi.Invoke(_notifyIcon, null);
                }
            }
        }

        private void OnDoubleClick(object sender, EventArgs e)
        {
            TrayMenuSpec spec = Logic.GetTrayMenuSpec(_trayState);
            if (!string.IsNullOrEmpty(spec.BoldAction))
            {
                RunAction(spec.BoldAction);
            }
        }

        private void FillMenu()
        {
            ContextMenuStrip menu = _notifyIcon.ContextMenuStrip;
            TrayMenuSpec spec = Logic.GetTrayMenuSpec(_trayState);
            menu.Items.Clear();
            ToolStripMenuItem header = new ToolStripMenuItem(spec.Header);
            header.Enabled = false;
            menu.Items.Add(header);
            for (int i = 0; i < spec.Items.Count; i++)
            {
                string label = spec.Items[i];
                if (label == "-")
                {
                    menu.Items.Add(new ToolStripSeparator());
                    continue;
                }
                ToolStripMenuItem item = new ToolStripMenuItem(label);
                if (label == spec.BoldAction)
                {
                    item.Font = new Font(item.Font, FontStyle.Bold);
                }
                string captured = label;
                item.Click += delegate { RunAction(captured); };
                menu.Items.Add(item);
            }
        }

        private void RunAction(string label)
        {
            if (label == "Open dashboard")
            {
                KarakosSetup.MainForm.OpenUrl(_status.DashboardUrl);
            }
            else if (label == "Open setup")
            {
                OpenWindow(new CliOptions());
            }
            else if (label == "Start" || label == "Try again")
            {
                _trayState = TrayState.Starting;
                RunVerb("start");
            }
            else if (label == "Stop")
            {
                RunVerb("stop");
            }
            else if (label == "Uninstall...")
            {
                CliOptions opts = new CliOptions();
                opts.Uninstall = true;
                OpenWindow(opts);
            }
            else if (label == "Close this icon")
            {
                if (_window != null && !_window.IsDisposed)
                {
                    _pollTimer.Stop();
                    _notifyIcon.Visible = false;
                    return;
                }
                ExitThread();
            }
        }

        private void RunVerb(string verb)
        {
            _acting = true;
            _silentSince = DateTime.MinValue;
            UpdateTrayVisuals();
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunAndCapture(new string[] { verb });
                Ui(delegate
                {
                    _acting = false;
                    if (res.ExitCode != 0)
                    {
                        _notifyIcon.ShowBalloonTip(10000, "Karakos",
                            verb == "stop" ? "Karakos could not be stopped." : "Karakos did not start. Try again, or restart the PC.",
                            ToolTipIcon.Warning);
                    }
                    Look();
                });
            });
        }

        // The status starts a PowerShell. While all is well, the dashboard's own answer is enough.
        private void Tick()
        {
            if (_looking || _acting)
            {
                return;
            }
            double sinceLook = (DateTime.UtcNow - _lastLook).TotalSeconds;
            if (_trayState == TrayState.Running && sinceLook < 600)
            {
                string url = _status.DashboardUrl;
                _looking = true;
                ThreadPool.QueueUserWorkItem(delegate(object unused)
                {
                    bool ok = Answers(url);
                    Ui(delegate
                    {
                        _looking = false;
                        if (!ok)
                        {
                            Look();
                        }
                        else
                        {
                            _silentSince = DateTime.MinValue;
                        }
                    });
                });
            }
            else if (sinceLook >= 60 || _trayState == TrayState.Starting || _silentSince != DateTime.MinValue)
            {
                Look();
            }
        }

        private void Look()
        {
            if (_looking || _acting)
            {
                return;
            }
            _looking = true;
            _lastLook = DateTime.UtcNow;
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunStatus();
                StatusInfo st = res.ExitCode == 0 ? Logic.ParseStatusJson(res.StdOut) : null;
                bool silent = st != null && st.State == "running" && st.SetupDone && !Answers(st.DashboardUrl);
                Ui(delegate
                {
                    _looking = false;
                    if (st == null || _acting)
                    {
                        return;
                    }
                    if (!silent)
                    {
                        _silentSince = DateTime.MinValue;
                    }
                    else if (_silentSince == DateTime.MinValue)
                    {
                        _silentSince = DateTime.UtcNow;
                    }
                    int seconds = silent ? (int)(DateTime.UtcNow - _silentSince).TotalSeconds : 0;
                    _status = st;
                    _trayState = Logic.ResolveTrayState(st, seconds);
                    UpdateTrayVisuals();
                });
            });
        }

        private static bool Answers(string url)
        {
            if (!Logic.IsWebAddress(url))
            {
                return false;
            }
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "GET";
                req.Timeout = 3000;
                req.AllowAutoRedirect = false;
                req.Proxy = null;
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    return ((int)resp.StatusCode) < 500;
                }
            }
            catch (WebException ex)
            {
                if (ex.Response != null)
                {
                    int code = (int)((HttpWebResponse)ex.Response).StatusCode;
                    ex.Response.Close();
                    return code < 500;
                }
                return false;
            }
        }

        private void UpdateTrayVisuals()
        {
            Icon next = Brand.CreateTrayIcon(_trayState, Brand.IsLightTaskbar(), SystemInformation.SmallIconSize.Width);
            Icon old = _currentIcon;
            _currentIcon = next;
            _notifyIcon.Icon = next;
            if (old != null)
            {
                old.Dispose();
            }
            _notifyIcon.Text = Logic.GetTrayMenuSpec(_trayState).Header;
        }

        protected override void ExitThreadCore()
        {
            _ended = true;
            _pollTimer.Stop();
            _notifyIcon.Visible = false;
            base.ExitThreadCore();
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                _ended = true;
                _pollTimer.Dispose();
                _notifyIcon.Visible = false;
                _notifyIcon.Dispose();
                if (_currentIcon != null)
                {
                    _currentIcon.Dispose();
                }
            }
            base.Dispose(disposing);
        }
    }
}
