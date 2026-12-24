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
        private const uint BCM_SETSHIELD = 0x160C;
        private const int BaseWidth = 560;
        private const int TallHeight = 440;
        private const int ShortHeight = 328;
        private const int BandHeight = 72;
        private const int StripHeight = 56;
        private const int DetailsGrow = 160;

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        private static extern IntPtr SendMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        private readonly ScriptRunner _runner;
        private readonly CliOptions _options;
        private readonly EventWaitHandle _activateEvent;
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
        private Thread _activateThread;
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

        public MainForm(ScriptRunner runner, CliOptions options, EventWaitHandle activateEvent)
        {
            _runner = runner;
            _options = options ?? new CliOptions();
            _activateEvent = activateEvent;
            _tracker = new ProgressTracker();
            _status = new StatusInfo();
            _limits = Logic.ComputeFormLimits(_status);
            _selectedMemory = 6;
            _selectedCpus = _limits.CpusDefault;
            _selectedDisk = _limits.DiskDefault;
            _pendingWslConfig = "";
            _failureNote = "";
            _scale = 1f;
            _renderOnly = false;

            _animTimer = new System.Windows.Forms.Timer();
            _animTimer.Interval = 50;
            _animTimer.Tick += OnAnimTick;

            _pollTimer = new System.Windows.Forms.Timer();
            _pollTimer.Interval = 3000;
            _pollTimer.Tick += OnPollTick;

            InitializeChrome();
            SetState(AppState.Size);

            if (!_renderOnly)
            {
                StartActivateListener();
                Shown += OnFirstShown;
                FormClosing += OnMainFormClosing;
            }
        }

        private void InitializeChrome()
        {
            Text = "Karakos";
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            AutoScaleDimensions = new SizeF(96f, 96f);
            BackColor = SystemColors.Window;
            ForeColor = SystemColors.ControlText;
            Font = new Font("Segoe UI", 9f, FontStyle.Regular, GraphicsUnit.Point);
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

        private void OnFirstShown(object sender, EventArgs e)
        {
            if (_options.Uninstall)
            {
                SetState(AppState.Uninstall);
                return;
            }

            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                StatusInfo st = FetchStatus();
                AppState target = Logic.StatusToState(st, _options.Resume, _options.Uninstall);
                SafeInvoke(delegate
                {
                    _status = st;
                    _limits = Logic.ComputeFormLimits(st);
                    _selectedDisk = _limits.DiskDefault;
                    _selectedCpus = _limits.CpusDefault;
                    _selectedMemory = Math.Max(_limits.MemoryMin, Math.Min(_limits.MemoryMax, 6));

                    if (_options.Resume)
                    {
                        _tracker.Seed("wsl", "done", "WSL is ready");
                        _tracker.Seed("download", "running", "Downloading Ubuntu");
                        SetState(AppState.Resumed);
                        StartCreate(false);
                        return;
                    }

                    if (target == AppState.Done)
                    {
                        EnsureStartAtSignIn();
                        if (!string.IsNullOrEmpty(st.DashboardUrl))
                        {
                            OpenUrl(st.DashboardUrl);
                        }
                        Close();
                        return;
                    }

                    if (target == AppState.Browser)
                    {
                        SetState(AppState.Browser);
                        OpenSetupUrlInBackground();
                        _pollTimer.Start();
                        return;
                    }

                    SetState(target);
                });
            });
        }

        private void StartActivateListener()
        {
            if (_activateEvent == null)
            {
                return;
            }
            _activateThread = new Thread(delegate()
            {
                while (!_disposing)
                {
                    try
                    {
                        if (_activateEvent.WaitOne(500))
                        {
                            SafeInvoke(delegate
                            {
                                if (WindowState == FormWindowState.Minimized)
                                {
                                    WindowState = FormWindowState.Normal;
                                }
                                Show();
                                BringToFront();
                                Activate();
                                SetForegroundWindow(Handle);
                            });
                        }
                    }
                    catch
                    {
                        break;
                    }
                }
            });
            _activateThread.IsBackground = true;
            _activateThread.Start();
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
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                StatusInfo st = FetchStatus();
                if (st.SetupDone)
                {
                    SafeInvoke(delegate
                    {
                        _pollTimer.Stop();
                        _status = st;
                        EnsureStartAtSignIn();
                        SetState(AppState.Done);
                    });
                }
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
            if (res.ExitCode == 0 && !string.IsNullOrEmpty(res.StdOut))
            {
                return Logic.ParseStatusJson(res.StdOut);
            }
            return new StatusInfo();
        }

        private void OpenSetupUrlInBackground()
        {
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunAndCapture(new string[] { "setup-url" });
                if (res.ExitCode == 0 && !string.IsNullOrEmpty(res.StdOut))
                {
                    string url = res.StdOut.Trim();
                    if (url.StartsWith("http://") || url.StartsWith("https://"))
                    {
                        OpenUrl(url);
                    }
                }
            });
        }

        private static void OpenUrl(string url)
        {
            try
            {
                Process.Start(url);
            }
            catch
            {
            }
        }

        public static void EnsureStartAtSignIn()
        {
            try
            {
                string exePath = Application.ExecutablePath;
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RunKeyPath))
                {
                    if (key != null)
                    {
                        key.SetValue(RunValueName, "\"" + exePath + "\" --tray");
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
            _headingLabel.Text = copy.Heading;
            _headingLabel.Font = new Font("Segoe UI Semibold", (state == AppState.Cancel ? 11.5f : 14f), FontStyle.Regular, GraphicsUnit.Point);
            _headingLabel.ForeColor = SystemColors.ControlText;
            _headingLabel.Location = new Point(padX, y);
            _headingLabel.Size = new Size(innerW, S(state == AppState.Cancel ? 24 : 28));
            _contentPanel.Controls.Add(_headingLabel);
            y += _headingLabel.Height + S(4);

            string bodyText = copy.Text;
            if (state == AppState.Failed && !string.IsNullOrEmpty(_failureNote) && _renderOnly)
            {
                bodyText = copy.Text;
            }
            _textLabel = new Label();
            _textLabel.Text = bodyText;
            _textLabel.Font = new Font("Segoe UI", 9f, FontStyle.Regular, GraphicsUnit.Point);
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
                codeBox.ReadOnly = true;
                codeBox.BorderStyle = BorderStyle.FixedSingle;
                codeBox.BackColor = SystemColors.Control;
                codeBox.ForeColor = SystemColors.ControlText;
                codeBox.Font = new Font("Consolas", 9.5f, FontStyle.Regular, GraphicsUnit.Point);
                codeBox.Text = preview.Replace("\n", Environment.NewLine);
                codeBox.Location = new Point(padX, y);
                codeBox.Size = new Size(innerW, S(68));
                _contentPanel.Controls.Add(codeBox);
                y += codeBox.Height + S(10);

                Label tail = new Label();
                tail.Text = "The change starts the next time Linux restarts.";
                tail.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
                tail.Location = new Point(padX, y);
                tail.Size = new Size(innerW, S(20));
                _contentPanel.Controls.Add(tail);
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
                    _detailsBox.Font = new Font("Consolas", 8.5f, FontStyle.Regular, GraphicsUnit.Point);
                    _detailsBox.BackColor = SystemColors.Control;
                    _detailsBox.ForeColor = SystemColors.ControlText;
                    _detailsBox.Location = new Point(padX, y + S(10));
                    _detailsBox.Size = new Size(innerW, S(DetailsGrow - 18));
                    _detailsBox.Text = _tracker.GetDetailsText();
                    _contentPanel.Controls.Add(_detailsBox);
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
                string raw = string.IsNullOrEmpty(_failureNote) ? _tracker.GetLastLine() : _failureNote;
                if (string.IsNullOrEmpty(raw))
                {
                    raw = "download: connection closed after 212 MB of 598 MB";
                }
                TextBox errBox = new TextBox();
                errBox.ReadOnly = true;
                errBox.BorderStyle = BorderStyle.FixedSingle;
                errBox.BackColor = SystemColors.Control;
                errBox.ForeColor = SystemColors.ControlText;
                errBox.Font = new Font("Consolas", 8.5f, FontStyle.Regular, GraphicsUnit.Point);
                errBox.Text = raw;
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
            memTitle.Font = new Font("Segoe UI Semibold", 9f, FontStyle.Regular, GraphicsUnit.Point);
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
                : "Without a limit, Windows gives Linux up to half of this PC's " + _status.HostMemory + " GB.";
            memHelp.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
            memHelp.Location = new Point(padX, y);
            memHelp.Size = new Size(innerW, S(18));
            _contentPanel.Controls.Add(memHelp);
            y += S(30);

            Label diskTitle = new Label();
            diskTitle.Text = "Disk";
            diskTitle.Font = new Font("Segoe UI Semibold", 9f, FontStyle.Regular, GraphicsUnit.Point);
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
            diskHelp.Text = _status.HostDiskFree + " GB is free on C:.";
            diskHelp.ForeColor = SystemInformation.HighContrast ? SystemColors.ControlText : SystemColors.GrayText;
            diskHelp.Location = new Point(padX, y);
            diskHelp.Size = new Size(S(300), S(18));
            _contentPanel.Controls.Add(diskHelp);
            y += S(32);

            _chkLan = new CheckBox();
            _chkLan.Text = "Reach Karakos from other devices at home";
            _chkLan.Font = new Font("Segoe UI Semibold", 9f, FontStyle.Regular, GraphicsUnit.Point);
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

            _stripPanel.ResumeLayout();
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
                        StartCreate(false);
                    }
                    break;
                case AppState.WslConfig:
                    StartCreate(true);
                    break;
                case AppState.Admin:
                    StartCreate(false);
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
                    OpenSetupUrlInBackground();
                    break;
                case AppState.Done:
                    EnsureStartAtSignIn();
                    if (!string.IsNullOrEmpty(_status.DashboardUrl))
                    {
                        OpenUrl(_status.DashboardUrl);
                    }
                    Close();
                    break;
                case AppState.Failed:
                    StartCreate(false);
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
                    StartCreate(false);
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
                h.Font = new Font("Segoe UI Semibold", 11.5f, FontStyle.Regular, GraphicsUnit.Point);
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

                if (dlg.ShowDialog(this) == DialogResult.Yes)
                {
                    _installRunning = false;
                    _runner.KillCurrent();
                    Close();
                }
            }
        }

        private void StartCreate(bool approvedWslConfig)
        {
            _installRunning = true;
            _failureNote = "";
            if (_state != AppState.Resumed)
            {
                SetState(AppState.Progress);
            }

            List<string> args = new List<string>();
            args.Add("create");
            args.Add("-Gui");
            args.Add("-ProgressJson");
            args.Add("-Disk");
            args.Add(_selectedDisk.ToString());
            if (_useMemoryLimit)
            {
                args.Add("-Memory");
                args.Add(_selectedMemory.ToString());
                args.Add("-Cpus");
                args.Add(_selectedCpus.ToString());
            }
            if (_useLan)
            {
                args.Add("-Lan");
            }
            if (approvedWslConfig)
            {
                args.Add("-Yes");
            }
            if (_options.Resume)
            {
                args.Add("-Resumed");
            }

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
                        SafeInvoke(delegate
                        {
                            if (_state == AppState.Resumed && ev != null && ev.Step != "wsl" && ev.Step != "download")
                            {
                                SetState(AppState.Progress);
                            }
                            if (_progressBar != null)
                            {
                                if (_tracker.LastPercent.HasValue)
                                {
                                    _progressBar.Style = ProgressBarStyle.Continuous;
                                    _progressBar.Value = Math.Max(0, Math.Min(100, _tracker.LastPercent.Value));
                                }
                                else
                                {
                                    _progressBar.Style = ProgressBarStyle.Marquee;
                                }
                            }
                            RefreshStepLabels();
                            if (_detailsBox != null)
                            {
                                _detailsBox.Text = _tracker.GetDetailsText();
                            }
                        });
                    },
                    delegate(string errLine)
                    {
                        _tracker.RecordRawLine(errLine);
                    });

                SafeInvoke(delegate
                {
                    _installRunning = false;
                    if (code == 0)
                    {
                        StatusInfo st = FetchStatus();
                        _status = st;
                        if (st.SetupDone)
                        {
                            EnsureStartAtSignIn();
                            SetState(AppState.Done);
                        }
                        else
                        {
                            SetState(AppState.Browser);
                            _pollTimer.Start();
                        }
                    }
                    else
                    {
                        _failureNote = _tracker.GetLastLine();
                        AppState next = Logic.ExitCodeToState(code, _tracker.LastStep, _tracker.LastText);
                        SetState(next);
                    }
                });
            });
            _workerThread.IsBackground = true;
            _workerThread.Start();
        }

        private void StartUninstall()
        {
            SetState(AppState.Removing);
            _workerThread = new Thread(delegate()
            {
                int code = _runner.RunStreaming(
                    new string[] { "uninstall", "-Yes", "-ProgressJson" },
                    delegate(string line)
                    {
                        ProgressEvent ev = Logic.ParseProgressLine(line);
                        if (ev != null) _tracker.Record(ev);
                        else _tracker.RecordRawLine(line);
                    },
                    delegate(string err)
                    {
                        _tracker.RecordRawLine(err);
                    });

                SafeInvoke(delegate
                {
                    if (code == 0)
                    {
                        RemoveStartAtSignIn();
                        SetState(AppState.Gone);
                    }
                    else
                    {
                        _failureNote = _tracker.GetLastLine();
                        SetState(AppState.Failed);
                    }
                });
            });
            _workerThread.IsBackground = true;
            _workerThread.Start();
        }

        public static void RenderStateToPng(AppState state, string outPath, float scale)
        {
            string dir = Path.GetDirectoryName(outPath);
            if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
            {
                Directory.CreateDirectory(dir);
            }

            MainForm form = new MainForm(new ScriptRunner(), new CliOptions(), null);
            form._renderOnly = true;
            form._scale = scale > 0f ? scale : 1f;
            form._status = new StatusInfo();
            form._limits = Logic.ComputeFormLimits(form._status);
            form._selectedMemory = 6;
            form._selectedCpus = 2;
            form._selectedDisk = 30;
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
                form.DrawToBitmap(bmp, new Rectangle(0, 0, form.ClientSize.Width, form.ClientSize.Height));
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

    public class TrayAppContext : ApplicationContext
    {
        private readonly ScriptRunner _runner;
        private readonly EventWaitHandle _activateEvent;
        private readonly NotifyIcon _notifyIcon;
        private readonly System.Windows.Forms.Timer _pollTimer;
        private StatusInfo _status;
        private TrayState _trayState;
        private int _noAnswerSeconds;
        private Icon _currentIcon;
        private MainForm _openWindow;

        public TrayAppContext(ScriptRunner runner, EventWaitHandle activateEvent)
        {
            _runner = runner;
            _activateEvent = activateEvent;
            _status = new StatusInfo();
            _trayState = TrayState.Starting;

            _notifyIcon = new NotifyIcon();
            _notifyIcon.Visible = true;
            _notifyIcon.MouseClick += OnMouseClick;
            _notifyIcon.DoubleClick += OnDoubleClick;

            _pollTimer = new System.Windows.Forms.Timer();
            _pollTimer.Interval = 15000;
            _pollTimer.Tick += delegate { RefreshStatus(); };

            UpdateTrayVisuals();
            RefreshStatus();
            _pollTimer.Start();
        }

        private void OnMouseClick(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left || e.Button == MouseButtons.Right)
            {
                ShowContextMenu();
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

        private void ShowContextMenu()
        {
            ContextMenuStrip menu = new ContextMenuStrip();
            TrayMenuSpec spec = Logic.GetTrayMenuSpec(_trayState);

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

            _notifyIcon.ContextMenuStrip = menu;
            MethodInfo mi = typeof(NotifyIcon).GetMethod("ShowContextMenu", BindingFlags.Instance | BindingFlags.NonPublic);
            if (mi != null)
            {
                mi.Invoke(_notifyIcon, null);
            }
        }

        private void RunAction(string label)
        {
            if (label == "Open dashboard" || label == "Try again")
            {
                if (!string.IsNullOrEmpty(_status.DashboardUrl))
                {
                    try { Process.Start(_status.DashboardUrl); } catch { }
                }
                else
                {
                    ThreadPool.QueueUserWorkItem(delegate { _runner.RunAndCapture(new string[] { "open" }); });
                }
            }
            else if (label == "Open setup")
            {
                ThreadPool.QueueUserWorkItem(delegate
                {
                    ScriptResult res = _runner.RunAndCapture(new string[] { "setup-url" });
                    if (res.ExitCode == 0 && !string.IsNullOrEmpty(res.StdOut))
                    {
                        try { Process.Start(res.StdOut.Trim()); } catch { }
                    }
                });
            }
            else if (label == "Start")
            {
                _trayState = TrayState.Starting;
                UpdateTrayVisuals();
                ThreadPool.QueueUserWorkItem(delegate
                {
                    _runner.RunAndCapture(new string[] { "start" });
                    RefreshStatus();
                });
            }
            else if (label == "Stop")
            {
                ThreadPool.QueueUserWorkItem(delegate
                {
                    _runner.RunAndCapture(new string[] { "stop" });
                    RefreshStatus();
                });
            }
            else if (label == "Uninstall...")
            {
                if (_openWindow != null && !_openWindow.IsDisposed)
                {
                    _openWindow.Activate();
                    return;
                }
                CliOptions opts = new CliOptions();
                opts.Uninstall = true;
                _openWindow = new MainForm(_runner, opts, _activateEvent);
                _openWindow.Show();
            }
            else if (label == "Close this icon")
            {
                ExitThread();
            }
        }

        private void RefreshStatus()
        {
            ThreadPool.QueueUserWorkItem(delegate(object unused)
            {
                ScriptResult res = _runner.RunStatus();
                if (res.ExitCode != 0 || string.IsNullOrEmpty(res.StdOut))
                {
                    return;
                }
                StatusInfo st = Logic.ParseStatusJson(res.StdOut);
                bool reachable = false;
                if (st.State == "running" && st.SetupDone && !string.IsNullOrEmpty(st.DashboardUrl))
                {
                    reachable = CheckDashboardReachable(st.DashboardUrl);
                }
                if (reachable || st.State != "running")
                {
                    _noAnswerSeconds = 0;
                }
                else
                {
                    _noAnswerSeconds += 15;
                }
                _status = st;
                _trayState = Logic.ResolveTrayState(st, _noAnswerSeconds);
                UpdateTrayVisuals();
            });
        }

        private static bool CheckDashboardReachable(string url)
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "GET";
                req.Timeout = 3000;
                req.AllowAutoRedirect = false;
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    return ((int)resp.StatusCode) < 500;
                }
            }
            catch (WebException ex)
            {
                if (ex.Response != null)
                {
                    ex.Response.Close();
                    return true;
                }
                return false;
            }
            catch
            {
                return false;
            }
        }

        private void UpdateTrayVisuals()
        {
            try
            {
                bool light = Brand.IsLightTaskbar();
                Icon next = Brand.CreateTrayIcon(_trayState, light, 32);
                Icon old = _currentIcon;
                _currentIcon = next;
                _notifyIcon.Icon = next;
                if (old != null)
                {
                    old.Dispose();
                }

                TrayMenuSpec spec = Logic.GetTrayMenuSpec(_trayState);
                string tip = spec.Header;
                if (tip.Length > 63)
                {
                    tip = tip.Substring(0, 63);
                }
                _notifyIcon.Text = tip;
            }
            catch
            {
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                _pollTimer.Stop();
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
