#nullable enable
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace EmAssistant.Overlay;

internal static class Program
{
    // Preferred default; if missing, overlay auto-picks newest save.
    public const string DefaultSlot = "30790";
    private const string PrefsFileName = "em_assistant_slot.txt";

    [STAThread]
    private static void Main(string[] args)
    {
        try
        {
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += (_, e) =>
                MessageBox.Show(e.Exception.ToString(), "Sideline UI error");
            AppDomain.CurrentDomain.UnhandledException += (_, e) =>
                MessageBox.Show(e.ExceptionObject?.ToString() ?? "unknown", "Sideline fatal");

            Application.SetHighDpiMode(HighDpiMode.SystemAware);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string? slot = null;
            int? parentPid = null;
            for (var i = 0; i < args.Length; i++)
            {
                var a = args[i];
                if ((a is "--slot" or "-s") && i + 1 < args.Length)
                {
                    slot = args[++i];
                }
                else if ((a is "--parent-pid" or "--pid") && i + 1 < args.Length
                         && int.TryParse(args[i + 1], out var pid))
                {
                    parentPid = pid;
                    i++;
                }
            }
            slot ??= LoadPreferredSlot();
            slot ??= DefaultSlot;

            using var mutex = new System.Threading.Mutex(true, "EmAssistantOverlay_SingleInstance", out var created);
            if (!created)
            {
                Native.BroadcastToggle();
                return;
            }

            Application.Run(new AdvisorForm(slot, parentPid));
        }
        catch (Exception ex)
        {
            MessageBox.Show(ex.ToString(), "Sideline startup failed");
        }
    }

    internal static string? LoadPreferredSlot()
    {
        try
        {
            var path = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "EMAssistant",
                PrefsFileName);
            if (File.Exists(path))
            {
                var text = File.ReadAllText(path).Trim();
                if (!string.IsNullOrWhiteSpace(text))
                    return text;
            }
        }
        catch { /* ignore */ }
        return null;
    }

    internal static void SavePreferredSlot(string slotId)
    {
        try
        {
            var dir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "EMAssistant");
            Directory.CreateDirectory(dir);
            File.WriteAllText(Path.Combine(dir, PrefsFileName), slotId);
        }
        catch { /* ignore */ }
    }
}

internal static class Native
{
    public const int WmToggleMe = 0x8001;
    public const int HotkeyId = 0xE001;
    public const uint ModNone = 0;
    public const uint VkF8 = 0x77;

    [DllImport("user32.dll")]
    public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

    [DllImport("user32.dll")]
    public static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr FindWindow(string? lpClassName, string lpWindowName);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    public static void BroadcastToggle()
    {
        foreach (var name in new[] { "Sideline", "EM Assistant", "EmAssistantOverlay" })
        {
            var hwnd = FindWindow(null, name);
            if (hwnd != IntPtr.Zero)
            {
                PostMessage(hwnd, WmToggleMe, IntPtr.Zero, IntPtr.Zero);
                return;
            }
        }

        foreach (var p in Process.GetProcessesByName("EmAssistantOverlay"))
        {
            try
            {
                if (p.MainWindowHandle != IntPtr.Zero)
                {
                    PostMessage(p.MainWindowHandle, WmToggleMe, IntPtr.Zero, IntPtr.Zero);
                    return;
                }
            }
            catch { /* next */ }
        }
    }
}

internal sealed class AdvisorForm : Form
{
    private string _slot;
    private readonly Label _status;
    private Label _titleLabel = null!;
    private readonly ComboBox _slotCombo;
    private readonly TabControl _tabs;
    private readonly RichTextBox _overview;
    private readonly RichTextBox _nowBox;
    private readonly ListBox _rosterList;
    private readonly RichTextBox _rosterAdvice;
    private readonly RichTextBox _mailBox;
    private readonly RichTextBox _chatBox;
    private readonly RichTextBox _scoutBox;
    private readonly RichTextBox _transferBox;
    private readonly RichTextBox _mapsBox;
    private readonly ListBox _staffList;
    private readonly RichTextBox _staffAdvice;
    private readonly RichTextBox _matchBox;
    private readonly RichTextBox _budgetBox;
    private readonly RichTextBox _sponsorsBox;
    private readonly Button _btnRefresh;
    private readonly Button _btnAckChat;

    private bool _busy;
    private bool _dragging;
    private Point _dragStart;
    private double _lastMapMtime;
    private double _lastSlotMtime;
    private bool _pollReady;
    private bool _slotComboReady;
    private string _lastMailFp = "";
    private string _lastTeam = "EM";
    private readonly System.Windows.Forms.Timer _pollTimer;
    private readonly System.Windows.Forms.Timer? _parentWatchTimer;
    private readonly int? _parentPid;
    private bool _forceExit;

    private Point _gripStart;
    private Size _sizeStart;
    private bool _resizing;

    private JsonElement? _dashboard;
    private readonly Dictionary<string, string> _rosterAdviceMap = new(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, string> _staffAdviceMap = new(StringComparer.OrdinalIgnoreCase);
    private readonly List<SlotInfo> _slotInfos = new();

    private sealed class SlotInfo
    {
        public string Id { get; init; } = "";
        public string Label { get; init; } = "";
        public override string ToString() => Label;
    }

    public AdvisorForm(string slot, int? parentPid = null)
    {
        _slot = slot;
        _parentPid = parentPid;
        Text = "Sideline";
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Location = new Point(60, 60);
        Size = new Size(640, 560);
        BackColor = Color.FromArgb(18, 20, 26);
        TopMost = true;
        ShowInTaskbar = true;
        MinimumSize = new Size(480, 360);
        DoubleBuffered = true;

        // Always watch parent/game so closing the game cannot leave overlay orphaned.
        _parentWatchTimer = new System.Windows.Forms.Timer { Interval = 1500 };
        _parentWatchTimer.Tick += (_, _) => CheckParentAlive();
        _parentWatchTimer.Start();

        if (_parentPid is int pid && pid > 0)
        {
            try
            {
                var parent = Process.GetProcessById(pid);
                parent.EnableRaisingEvents = true;
                parent.Exited += (_, _) =>
                {
                    void Go() => ExitBecauseParentGone();
                    if (IsHandleCreated)
                        BeginInvoke(Go);
                    else
                        ExitBecauseParentGone();
                };
            }
            catch
            {
                // Parent missing at start — poll will catch it
            }
        }

        var title = BuildTitleBar();
        var toolbar = new Panel
        {
            Dock = DockStyle.Top,
            Height = 44,
            BackColor = Color.FromArgb(18, 20, 26),
            Padding = new Padding(10, 8, 10, 6),
        };

        _slotCombo = new ComboBox
        {
            DropDownStyle = ComboBoxStyle.DropDownList,
            FlatStyle = FlatStyle.Flat,
            BackColor = Color.FromArgb(28, 34, 46),
            ForeColor = Color.FromArgb(236, 242, 248),
            Font = new Font("Segoe UI", 9f),
            IntegralHeight = false,
            MaxDropDownItems = 12,
        };
        _slotCombo.SelectedIndexChanged += SlotCombo_SelectedIndexChanged;

        _btnRefresh = MakeActionButton("Обновить");
        _btnRefresh.Click += (_, _) => RefreshDashboard(forceMatch: false, focusTab: null);
        _btnAckChat = MakeActionButton("Ответил");
        _btnAckChat.Click += (_, _) => AckPendingChat();
        toolbar.Controls.Add(_slotCombo);
        toolbar.Controls.Add(_btnRefresh);
        toolbar.Controls.Add(_btnAckChat);
        toolbar.Resize += (_, _) => LayoutToolbar(toolbar);

        _status = new Label
        {
            Dock = DockStyle.Top,
            Height = 22,
            Padding = new Padding(12, 0, 12, 0),
            ForeColor = Color.FromArgb(120, 190, 170),
            Font = new Font("Segoe UI", 9f),
            Text = "F8 — скрыть · developed by mderick.dev · Обзор / Сейчас / …",
            BackColor = Color.FromArgb(18, 20, 26),
        };

        _tabs = new TabControl
        {
            Dock = DockStyle.Fill,
            Font = new Font("Segoe UI", 9.5f),
        };

        _overview = MakeRich();
        _nowBox = MakeRich();
        _mailBox = MakeRich();
        _chatBox = MakeRich();
        _scoutBox = MakeRich();
        _transferBox = MakeRich();
        _mapsBox = MakeRich();
        _matchBox = MakeRich();
        _budgetBox = MakeRich();
        _sponsorsBox = MakeRich();
        _rosterAdvice = MakeRich();
        _staffAdvice = MakeRich();

        _rosterList = MakeList();
        _rosterList.SelectedIndexChanged += (_, _) => ShowSelectedRosterAdvice();
        _staffList = MakeList();
        _staffList.SelectedIndexChanged += (_, _) => ShowSelectedStaffAdvice();

        _tabs.TabPages.Add(WrapSingle(_overview, "Обзор"));
        _tabs.TabPages.Add(WrapSingle(_nowBox, "Сейчас"));
        _tabs.TabPages.Add(WrapSplit(_rosterList, _rosterAdvice, "Состав"));
        _tabs.TabPages.Add(WrapSingle(_mailBox, "Почта"));
        _tabs.TabPages.Add(WrapSingle(_chatBox, "Чат"));
        _tabs.TabPages.Add(WrapSingle(_scoutBox, "Скаутинг"));
        _tabs.TabPages.Add(WrapSingle(_transferBox, "Трансферы"));
        _tabs.TabPages.Add(WrapSplit(_staffList, _staffAdvice, "Штат"));
        _tabs.TabPages.Add(WrapSingle(_sponsorsBox, "Спонсоры"));
        _tabs.TabPages.Add(WrapSingle(_budgetBox, "Бюджет"));
        _tabs.TabPages.Add(WrapSingle(_mapsBox, "Карты"));
        _tabs.TabPages.Add(WrapSingle(_matchBox, "Матч"));

        var body = new Panel
        {
            Dock = DockStyle.Fill,
            Padding = new Padding(10, 0, 10, 10),
            BackColor = Color.FromArgb(18, 20, 26),
        };
        body.Controls.Add(_tabs);

        var grip = new Panel
        {
            Width = 18,
            Height = 18,
            BackColor = Color.FromArgb(46, 200, 148),
            Cursor = Cursors.SizeNWSE,
            Anchor = AnchorStyles.Bottom | AnchorStyles.Right,
        };
        grip.Location = new Point(ClientSize.Width - 18, ClientSize.Height - 18);
        grip.MouseDown += Grip_MouseDown;
        grip.MouseMove += Grip_MouseMove;
        grip.MouseUp += (_, _) => _resizing = false;
        Resize += (_, _) => grip.Location = new Point(ClientSize.Width - 18, ClientSize.Height - 18);

        Controls.Add(body);
        Controls.Add(_status);
        Controls.Add(toolbar);
        Controls.Add(title);
        Controls.Add(grip);
        grip.BringToFront();
        LayoutToolbar(toolbar);

        Load += (_, _) =>
        {
            Native.RegisterHotKey(Handle, Native.HotkeyId, Native.ModNone, Native.VkF8);
            ReloadSlotList(selectId: _slot, thenRefresh: true);
            _pollReady = true;
        };
        FormClosed += (_, _) => Native.UnregisterHotKey(Handle, Native.HotkeyId);

        _pollTimer = new System.Windows.Forms.Timer { Interval = 2500 };
        _pollTimer.Tick += (_, _) => PollSaves();
        _pollTimer.Start();
    }

    private void LayoutToolbar(Panel toolbar)
    {
        var w = Math.Max(200, toolbar.ClientSize.Width - 20);
        var comboW = Math.Max(160, (int)(w * 0.52));
        var rest = Math.Max(160, w - comboW - 8);
        var btnW = Math.Max(72, (rest - 8) / 2);
        _slotCombo.SetBounds(10, 8, comboW, 28);
        _btnRefresh.SetBounds(10 + comboW + 8, 8, btnW, 28);
        _btnAckChat.SetBounds(10 + comboW + 8 + btnW + 8, 8, btnW, 28);
    }

    private void AckPendingChat()
    {
        if (_busy) return;
        _busy = true;
        _btnRefresh.Enabled = false;
        _btnAckChat.Enabled = false;
        _status.Text = "Помечаю чат как отвеченный...";
        _status.ForeColor = Color.FromArgb(230, 190, 90);

        var slot = _slot;
        var workDir = EmAssistantDir;
        Task.Run(() =>
        {
            string raw;
            try
            {
                raw = RunPython(workDir, $"ack-chat --slot {slot} --all")
                      ?? "{\"ok\":false,\"error\":\"empty\"}";
            }
            catch (Exception ex)
            {
                raw = JsonSerializer.Serialize(new { ok = false, error = ex.Message });
            }

            BeginInvoke(() =>
            {
                try
                {
                    using var doc = JsonDocument.Parse(raw);
                    var root = doc.RootElement;
                    var n = root.TryGetProperty("acked", out var a) ? a.GetInt32() : 0;
                    _status.Text = n > 0
                        ? $"Чат скрыт ({n}). Сейв догонит позже."
                        : "Нечего скрывать — чат уже чист.";
                    _status.ForeColor = Color.FromArgb(120, 190, 170);
                }
                catch
                {
                    _status.Text = "Ошибка ack-chat";
                    _status.ForeColor = Color.FromArgb(255, 120, 100);
                }
                _busy = false;
                _btnRefresh.Enabled = true;
                _btnAckChat.Enabled = true;
                RefreshDashboard(forceMatch: false, focusTab: "chat");
            });
        });
    }

    private Panel BuildTitleBar()
    {
        var title = new Panel
        {
            Dock = DockStyle.Top,
            Height = 36,
            BackColor = Color.FromArgb(28, 34, 46),
            Cursor = Cursors.SizeAll,
        };
        title.MouseDown += Title_MouseDown;
        title.MouseMove += Title_MouseMove;
        title.MouseUp += (_, _) => _dragging = false;

        var accent = new Panel
        {
            Dock = DockStyle.Bottom,
            Height = 3,
            BackColor = Color.FromArgb(46, 200, 148),
        };
        title.Controls.Add(accent);

        _titleLabel = new Label
        {
            Text = $"  Sideline  ·  slot {_slot}",
            Dock = DockStyle.Fill,
            ForeColor = Color.FromArgb(236, 242, 248),
            Font = new Font("Segoe UI Semibold", 11f, FontStyle.Bold),
            TextAlign = ContentAlignment.MiddleLeft,
            BackColor = Color.Transparent,
        };
        _titleLabel.MouseDown += Title_MouseDown;
        _titleLabel.MouseMove += Title_MouseMove;
        _titleLabel.MouseUp += (_, _) => _dragging = false;
        title.Controls.Add(_titleLabel);

        var credit = new Label
        {
            Text = "mderick.dev  ",
            Dock = DockStyle.Right,
            AutoSize = false,
            Width = 96,
            ForeColor = Color.FromArgb(110, 130, 145),
            Font = new Font("Segoe UI", 8.5f),
            TextAlign = ContentAlignment.MiddleRight,
            BackColor = Color.Transparent,
            Cursor = Cursors.Hand,
        };
        credit.Click += (_, _) =>
        {
            try
            {
                Process.Start(new ProcessStartInfo("https://mderick.dev") { UseShellExecute = true });
            }
            catch { /* ignore */ }
        };
        title.Controls.Add(credit);

        var btnClose = MakeIconButton("×", Color.FromArgb(220, 90, 80));
        btnClose.Dock = DockStyle.Right;
        btnClose.Width = 40;
        btnClose.Click += (_, _) => Hide();
        title.Controls.Add(btnClose);
        // Close must be rightmost: add order with Dock.Right is reverse
        title.Controls.SetChildIndex(btnClose, 0);
        title.Controls.SetChildIndex(credit, 1);
        return title;
    }

    private static RichTextBox MakeRich() => new()
    {
        Dock = DockStyle.Fill,
        ReadOnly = true,
        BorderStyle = BorderStyle.None,
        BackColor = Color.FromArgb(12, 14, 18),
        ForeColor = Color.FromArgb(220, 224, 230),
        Font = new Font("Consolas", 10f),
        ScrollBars = RichTextBoxScrollBars.Vertical,
        DetectUrls = false,
        WordWrap = true,
    };

    private static ListBox MakeList() => new()
    {
        Dock = DockStyle.Fill,
        BackColor = Color.FromArgb(16, 18, 24),
        ForeColor = Color.FromArgb(220, 224, 230),
        BorderStyle = BorderStyle.None,
        Font = new Font("Segoe UI", 10f),
        IntegralHeight = false,
    };

    private static TabPage WrapSingle(Control content, string title)
    {
        var page = new TabPage(title) { BackColor = Color.FromArgb(18, 20, 26) };
        var pad = new Panel { Dock = DockStyle.Fill, Padding = new Padding(0, 6, 0, 0) };
        pad.Controls.Add(content);
        page.Controls.Add(pad);
        return page;
    }

    private static TabPage WrapSplit(Control left, Control right, string title)
    {
        var page = new TabPage(title) { BackColor = Color.FromArgb(18, 20, 26) };
        var split = new SplitContainer
        {
            Dock = DockStyle.Fill,
            Orientation = Orientation.Vertical,
            SplitterDistance = 220,
            BackColor = Color.FromArgb(18, 20, 26),
        };
        split.Panel1.Controls.Add(left);
        split.Panel2.Controls.Add(right);
        page.Controls.Add(split);
        return page;
    }

    private static Button MakeActionButton(string text) => new()
    {
        Text = text,
        FlatStyle = FlatStyle.Flat,
        BackColor = Color.FromArgb(40, 52, 70),
        ForeColor = Color.White,
        Font = new Font("Segoe UI Semibold", 9.5f, FontStyle.Bold),
        Cursor = Cursors.Hand,
        FlatAppearance =
        {
            BorderSize = 0,
            MouseOverBackColor = Color.FromArgb(55, 75, 100),
            MouseDownBackColor = Color.FromArgb(46, 200, 148),
        },
    };

    private static Button MakeIconButton(string text, Color hover) => new()
    {
        Text = text,
        FlatStyle = FlatStyle.Flat,
        BackColor = Color.FromArgb(28, 34, 46),
        ForeColor = Color.FromArgb(220, 224, 230),
        Font = new Font("Segoe UI", 12f, FontStyle.Bold),
        Cursor = Cursors.Hand,
        FlatAppearance = { BorderSize = 0, MouseOverBackColor = hover },
    };

    protected override void WndProc(ref Message m)
    {
        const int wmHotkey = 0x0312;
        if (m.Msg == wmHotkey && m.WParam.ToInt32() == Native.HotkeyId)
        {
            ToggleVisible();
            return;
        }

        if (m.Msg == Native.WmToggleMe)
        {
            ToggleVisible();
            return;
        }

        base.WndProc(ref m);
    }

    private void ToggleVisible()
    {
        if (Visible) Hide();
        else
        {
            Show();
            WindowState = FormWindowState.Normal;
            BringToFront();
            Native.SetForegroundWindow(Handle);
        }
    }

    private void Title_MouseDown(object? sender, MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left) return;
        _dragging = true;
        _dragStart = e.Location;
    }

    private void Title_MouseMove(object? sender, MouseEventArgs e)
    {
        if (!_dragging) return;
        var screen = PointToScreen(e.Location);
        Location = new Point(screen.X - _dragStart.X, screen.Y - _dragStart.Y);
    }

    private void Grip_MouseDown(object? sender, MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left) return;
        _resizing = true;
        _gripStart = Cursor.Position;
        _sizeStart = Size;
    }

    private void Grip_MouseMove(object? sender, MouseEventArgs e)
    {
        if (!_resizing || e.Button != MouseButtons.Left)
        {
            _resizing = false;
            return;
        }

        var dx = Cursor.Position.X - _gripStart.X;
        var dy = Cursor.Position.Y - _gripStart.Y;
        Size = new Size(
            Math.Max(MinimumSize.Width, _sizeStart.Width + dx),
            Math.Max(MinimumSize.Height, _sizeStart.Height + dy));
    }

    private void PollSaves()
    {
        var mapMtime = GetLatestMapStatsMtime();
        var slotMtime = GetSlotDataMtime();

        if (!_pollReady)
        {
            _lastMapMtime = mapMtime;
            _lastSlotMtime = slotMtime;
            _pollReady = true;
            return;
        }

        if (mapMtime > _lastMapMtime)
        {
            _lastMapMtime = mapMtime;
            _lastSlotMtime = Math.Max(_lastSlotMtime, slotMtime);
            RefreshDashboard(forceMatch: true, reason: "Новая карта", focusTab: "match");
            return;
        }

        if (slotMtime > _lastSlotMtime)
        {
            _lastSlotMtime = slotMtime;
            // Fast check: only full refresh if actionable mail fingerprint changed
            CheckStateAndMaybeRefresh();
        }
    }

    private void CheckStateAndMaybeRefresh()
    {
        if (_busy) return;
        _busy = true;
        var slot = _slot;
        var workDir = EmAssistantDir;
        var prevFp = _lastMailFp;

        Task.Run(() =>
        {
            string raw;
            try
            {
                raw = RunPython(workDir, $"state --slot {slot}") ?? "{\"ok\":false}";
            }
            catch (Exception ex)
            {
                raw = JsonSerializer.Serialize(new { ok = false, error = ex.Message });
            }

            BeginInvoke(() =>
            {
                _busy = false;
                try
                {
                    using var doc = JsonDocument.Parse(raw);
                    var root = doc.RootElement;
                    if (!root.TryGetProperty("ok", out var ok) || !ok.GetBoolean())
                        return;

                    var fp = root.TryGetProperty("mail_fp", out var m) ? (m.GetString() ?? "") : "";
                    var unread = root.TryGetProperty("unread_mail", out var u) ? u.GetInt32() : 0;
                    var pendingChats = root.TryGetProperty("pending_chats", out var pc) ? pc.GetInt32() : 0;

                    if (!string.IsNullOrEmpty(fp) && fp != prevFp)
                    {
                        var focus = pendingChats > 0 && fp.Contains("chat|", StringComparison.Ordinal)
                            ? "chat"
                            : "mail";
                        var reason = focus == "chat" ? "Новый разговор" : "Новая почта";
                        RefreshDashboard(forceMatch: false, reason: reason, focusTab: focus);
                    }
                    else
                    {
                        // Skip day / unrelated save bump — quiet status only
                        var date = root.TryGetProperty("date", out var d) ? d.GetString() : null;
                        var dateShort = date != null && date.Length >= 10 ? date.Substring(0, 10) : "?";
                        var chatBit = pendingChats > 0 ? $" · чат {pendingChats}" : "";
                        _status.Text = $"{_lastTeam} · {dateShort} · непрочит. {unread}{chatBit} · день без новых писем";
                        _status.ForeColor = Color.FromArgb(120, 190, 170);
                        if (!string.IsNullOrEmpty(fp))
                            _lastMailFp = fp;
                    }
                }
                catch
                {
                    // ignore parse errors on soft poll
                }
            });
        });
    }

    private double GetSlotDataMtime()
    {
        var path = Path.Combine(SaveSlotDir, "SlotData.mpack");
        if (!File.Exists(path)) return 0;
        return File.GetLastWriteTimeUtc(path).Ticks;
    }

    private string SaveSlotDir
    {
        get
        {
            var userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            return Path.Combine(
                userProfile,
                "AppData", "LocalLow", "NeuronaGames", "EsportsManager", "Save", _slot);
        }
    }

    private void SlotCombo_SelectedIndexChanged(object? sender, EventArgs e)
    {
        if (!_slotComboReady || _slotCombo.SelectedItem is not SlotInfo info)
            return;
        if (string.Equals(info.Id, _slot, StringComparison.OrdinalIgnoreCase))
            return;
        SwitchSlot(info.Id, info.Label);
    }

    private void SwitchSlot(string slotId, string? label = null)
    {
        _slot = slotId;
        Program.SavePreferredSlot(slotId);
        _titleLabel.Text = $"  Sideline  ·  slot {_slot}";
        _lastMailFp = "";
        _lastMapMtime = GetLatestMapStatsMtime();
        _lastSlotMtime = GetSlotDataMtime();
        _status.Text = $"Сейв {_slot}" + (string.IsNullOrEmpty(label) ? "" : $" · {label}") + " — загрузка...";
        _status.ForeColor = Color.FromArgb(230, 190, 90);
        RefreshDashboard(forceMatch: false, reason: $"Сейв {_slot}");
    }

    private void ReloadSlotList(string? selectId, bool thenRefresh)
    {
        var workDir = EmAssistantDir;
        Task.Run(() =>
        {
            var raw = RunPython(workDir, "slots") ?? "{\"ok\":false}";
            BeginInvoke(new Action(() =>
            {
                ApplySlotList(raw, selectId, thenRefresh);
            }));
        });
    }

    private void ApplySlotList(string raw, string? selectId, bool thenRefresh)
    {
        try
        {
            using var doc = JsonDocument.Parse(raw);
            var root = doc.RootElement;
            _slotInfos.Clear();
            if (root.TryGetProperty("ok", out var ok) && ok.GetBoolean()
                && root.TryGetProperty("slots", out var arr) && arr.ValueKind == JsonValueKind.Array)
            {
                foreach (var s in arr.EnumerateArray())
                {
                    var id = s.TryGetProperty("id", out var idEl) ? (idEl.GetString() ?? "") : "";
                    if (string.IsNullOrWhiteSpace(id)) continue;
                    var label = s.TryGetProperty("label", out var lb) ? (lb.GetString() ?? id) : id;
                    _slotInfos.Add(new SlotInfo { Id = id, Label = label });
                }
            }

            _slotComboReady = false;
            _slotCombo.BeginUpdate();
            _slotCombo.Items.Clear();
            foreach (var info in _slotInfos)
                _slotCombo.Items.Add(info);
            _slotCombo.EndUpdate();

            string? pick = selectId;
            if (string.IsNullOrWhiteSpace(pick) || !_slotInfos.Any(x => x.Id == pick))
                pick = _slotInfos.FirstOrDefault()?.Id;

            if (pick != null)
            {
                var idx = _slotInfos.FindIndex(x => x.Id == pick);
                if (idx >= 0)
                    _slotCombo.SelectedIndex = idx;
                if (!string.Equals(_slot, pick, StringComparison.OrdinalIgnoreCase))
                {
                    _slot = pick;
                    Program.SavePreferredSlot(pick);
                    _titleLabel.Text = $"  Sideline  ·  slot {_slot}";
                }
            }
            else
            {
                _status.Text = "Нет сохранений в папке Save";
                _status.ForeColor = Color.FromArgb(255, 120, 100);
            }

            _slotComboReady = true;
            _lastMapMtime = GetLatestMapStatsMtime();
            _lastSlotMtime = GetSlotDataMtime();

            if (thenRefresh && !string.IsNullOrWhiteSpace(_slot) && _slotInfos.Count > 0)
                RefreshDashboard(forceMatch: false);
        }
        catch (Exception ex)
        {
            _slotComboReady = true;
            _status.Text = "Ошибка списка сейвов: " + ex.Message;
            _status.ForeColor = Color.FromArgb(255, 120, 100);
            if (thenRefresh)
                RefreshDashboard(forceMatch: false);
        }
    }

    private double GetLatestMapStatsMtime()
    {
        var dir = Path.Combine(SaveSlotDir, "MapOverallRecord");
        if (!Directory.Exists(dir)) return 0;
        double max = 0;
        foreach (var file in Directory.EnumerateFiles(dir, "MapStats_*.mpack"))
        {
            var t = File.GetLastWriteTimeUtc(file).Ticks;
            if (t > max) max = t;
        }
        return max;
    }

    private static string EmAssistantDir
    {
        get
        {
            var exeDir = AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            var fromPlugins = Path.GetFullPath(Path.Combine(exeDir, "..", "..", "..", "em-assistant"));
            if (File.Exists(Path.Combine(fromPlugins, "em_assistant", "main.py")))
                return fromPlugins;
            var fromDev = Path.GetFullPath(Path.Combine(exeDir, "..", "..", "..", ".."));
            if (File.Exists(Path.Combine(fromDev, "em_assistant", "main.py")))
                return fromDev;
            if (File.Exists(Path.Combine(exeDir, "em_assistant", "main.py")))
                return exeDir;
            return fromPlugins;
        }
    }

    private void RefreshDashboard(bool forceMatch, string? reason = null, string? focusTab = null)
    {
        if (_busy) return;
        _busy = true;
        _btnRefresh.Enabled = false;
        _btnAckChat.Enabled = false;
        if (reason != null)
        {
            _status.Text = $"{reason} — обновление...";
            _status.ForeColor = Color.FromArgb(230, 190, 90);
        }
        else
        {
            _status.Text = "Обновление...";
            _status.ForeColor = Color.FromArgb(230, 190, 90);
        }

        var slot = _slot;
        var workDir = EmAssistantDir;
        var includeMatch = forceMatch;
        var previousMailFp = _lastMailFp;

        Task.Run(() =>
        {
            string raw;
            try
            {
                var args = includeMatch
                    ? $"json --slot {slot} --include-match"
                    : $"json --slot {slot}";
                raw = RunPython(workDir, args) ?? "{\"ok\":false,\"error\":\"empty\"}";
            }
            catch (Exception ex)
            {
                raw = JsonSerializer.Serialize(new { ok = false, error = ex.Message });
            }

            BeginInvoke(() =>
            {
                ApplyDashboard(raw, forceMatch, focusTab, previousMailFp);
                _busy = false;
                _btnRefresh.Enabled = true;
                _btnAckChat.Enabled = true;
            });
        });
    }

    private void ApplyDashboard(string raw, bool forceMatch, string? focusTab, string previousMailFp)
    {
        try
        {
            using var doc = JsonDocument.Parse(raw);
            var root = doc.RootElement.Clone();
            if (!root.TryGetProperty("ok", out var ok) || !ok.GetBoolean())
            {
                var err = root.TryGetProperty("error", out var e) ? e.GetString() : raw;
                SetColored(_overview, err ?? "Ошибка");
                _status.Text = "Ошибка загрузки";
                _status.ForeColor = Color.FromArgb(255, 120, 100);
                return;
            }

            _dashboard = root;
            var team = root.GetProperty("team").GetString() ?? "EM";
            _lastTeam = team;
            var date = root.TryGetProperty("date", out var d) ? d.GetString() : null;
            var dateShort = date != null && date.Length >= 10 ? date.Substring(0, 10) : "?";
            Text = "Sideline";

            var mailFp = root.TryGetProperty("mail_fp", out var mfp) ? (mfp.GetString() ?? "") : "";
            var mailChanged = !string.IsNullOrEmpty(mailFp) && mailFp != previousMailFp && !string.IsNullOrEmpty(previousMailFp);
            _lastMailFp = string.IsNullOrEmpty(mailFp) ? previousMailFp : mailFp;

            var unread = root.TryGetProperty("unread_mail", out var um) ? um.GetInt32() : 0;
            var pendingChats = root.TryGetProperty("pending_chats", out var pch) ? pch.GetInt32() : 0;
            var chatBit = pendingChats > 0 ? $" · чат {pendingChats}" : "";
            _status.Text = $"{team} · {dateShort} · непрочит. {unread}{chatBit} · {DateTime.Now:HH:mm:ss}";
            _status.ForeColor = Color.FromArgb(120, 190, 170);

            // Overview
            var overview = new StringBuilder();
            if (root.TryGetProperty("hints", out var hints) && hints.ValueKind == JsonValueKind.Array)
            {
                foreach (var h in hints.EnumerateArray())
                    overview.AppendLine(h.GetString());
                overview.AppendLine();
            }
            AppendSection(overview, root, "overview");
            SetColored(_overview, overview.ToString());

            // Now / mail / chat / scout / transfer / sponsors / budget
            SetColored(_nowBox, SectionText(root, "now"));
            SetColored(_mailBox, SectionText(root, "mail"));
            SetColored(_chatBox, SectionText(root, "chat"));
            SetColored(_scoutBox, SectionText(root, "scout"));
            SetColored(_transferBox, SectionText(root, "transfer"));
            SetColored(_sponsorsBox, SectionText(root, "sponsors"));
            SetColored(_budgetBox, SectionText(root, "budget"));

            // Maps / tournament prep / form trends
            var mapsSb = new StringBuilder();
            AppendSection(mapsSb, root, "tactics");
            AppendSection(mapsSb, root, "tournament");
            AppendSection(mapsSb, root, "form");
            var mapsText = mapsSb.ToString().Trim();
            SetColored(
                _mapsBox,
                string.IsNullOrWhiteSpace(mapsText)
                    ? "Пока нет статистики карт и формы. Сыграйте матчи — появится map pool и тренды."
                    : mapsText);

            // Match only when forced
            var matchText = SectionText(root, "match");
            if (forceMatch && !string.IsNullOrWhiteSpace(matchText))
            {
                SetColored(_matchBox, matchText);
            }
            else if (string.IsNullOrWhiteSpace(_matchBox.Text) || _matchBox.Text.StartsWith("Матч обновляется") || _matchBox.Text.StartsWith("Нажми"))
            {
                SetColored(_matchBox, "Матч обновляется только после новой карты (не при skip day).\nПосле поражения оверлей откроет эту вкладку сам.");
            }

            // Roster list + advice map
            _rosterAdviceMap.Clear();
            _rosterList.Items.Clear();
            var teamOverview = "";
            if (root.TryGetProperty("sections", out var sectionsPre) &&
                sectionsPre.TryGetProperty("roster", out var rosterAll))
            {
                foreach (var rec in rosterAll.EnumerateArray())
                {
                    var kind = "";
                    if (rec.TryGetProperty("meta", out var m0) && m0.TryGetProperty("kind", out var k0))
                        kind = k0.GetString() ?? "";
                    if (kind is "summary" or "plan")
                    {
                        var t = rec.GetProperty("title").GetString() ?? "";
                        var detailTxt = rec.TryGetProperty("detail", out var dd) ? (dd.GetString() ?? "") : "";
                        teamOverview += $"[{(kind == "summary" ? "ОБЗОР" : "ПЛАН")}] {t}\n{detailTxt}\n\n";
                    }
                }
            }
            if (!string.IsNullOrWhiteSpace(teamOverview))
                _rosterAdviceMap["__team__"] = teamOverview.Trim();

            _rosterList.Items.Add("▸ Команда — обзор и план");
            if (root.TryGetProperty("roster", out var roster) && roster.ValueKind == JsonValueKind.Array)
            {
                // Starters first, then bench
                var players = roster.EnumerateArray().ToList();
                players.Sort((a, b) =>
                {
                    var sa = a.TryGetProperty("is_starter", out var xa) && xa.GetBoolean() ? 0 : 1;
                    var sb = b.TryGetProperty("is_starter", out var xb) && xb.GetBoolean() ? 0 : 1;
                    if (sa != sb) return sa.CompareTo(sb);
                    var ska = a.TryGetProperty("skill", out var skaEl) ? skaEl.GetDouble() : 0;
                    var skb = b.TryGetProperty("skill", out var skbEl) ? skbEl.GetDouble() : 0;
                    return skb.CompareTo(ska);
                });
                foreach (var p in players)
                {
                    var nick = p.GetProperty("nick").GetString() ?? "?";
                    var role = p.GetProperty("role").GetString() ?? "?";
                    var skill = p.GetProperty("skill").GetDouble();
                    var morale = p.GetProperty("morale").GetInt32();
                    var status = p.TryGetProperty("status", out var st) ? (st.GetString() ?? "") : "";
                    var slot = p.TryGetProperty("slot", out var sl) ? (sl.GetString() ?? "") : "";
                    var tw = p.TryGetProperty("language", out var lg) ? lg.GetDouble() : 0;
                    var locked = p.TryGetProperty("transfer_locked", out var lk) && lk.ValueKind == JsonValueKind.True;
                    var lockMark = locked ? " 🔒" : "";
                    var slotMark = slot == "основа" ? "★" : (slot == "запас" ? "☆" : "·");
                    _rosterList.Items.Add($"{nick}  {slotMark}{slot}  {role}  sk{skill:0}  м{morale}  TW{tw:0}  {status}{lockMark}");
                }
            }
            if (root.TryGetProperty("sections", out var sections) &&
                sections.TryGetProperty("roster", out var rosterRecs))
            {
                foreach (var rec in rosterRecs.EnumerateArray())
                {
                    if (!rec.TryGetProperty("meta", out var meta)) continue;
                    if (!meta.TryGetProperty("nick", out var nickEl)) continue;
                    var nick = nickEl.GetString();
                    if (string.IsNullOrEmpty(nick)) continue;
                    var title = rec.GetProperty("title").GetString();
                    var detail = rec.GetProperty("detail").GetString();
                    _rosterAdviceMap[nick] = $"{title}\n\n{detail}";
                }
            }
            if (_rosterList.Items.Count > 0 && _rosterList.SelectedIndex < 0)
                _rosterList.SelectedIndex = 0;
            else
                ShowSelectedRosterAdvice();

            // Staff
            _staffAdviceMap.Clear();
            _staffList.Items.Clear();
            if (root.TryGetProperty("staff", out var staff) && staff.ValueKind == JsonValueKind.Array)
            {
                foreach (var s in staff.EnumerateArray())
                {
                    var name = s.GetProperty("name").GetString() ?? "?";
                    var role = s.GetProperty("role").GetString() ?? "?";
                    var overall = s.GetProperty("overall").GetDouble();
                    _staffList.Items.Add($"{name}  ·  {role}  ·  OVR {overall:0}");
                }
            }
            if (root.TryGetProperty("sections", out var sections2) &&
                sections2.TryGetProperty("staff", out var staffRecs))
            {
                foreach (var rec in staffRecs.EnumerateArray())
                {
                    if (!rec.TryGetProperty("meta", out var meta)) continue;
                    string? key = null;
                    if (meta.TryGetProperty("name", out var n)) key = n.GetString();
                    else if (meta.TryGetProperty("person", out var p)) key = p.GetString();
                    if (string.IsNullOrEmpty(key)) continue;
                    var title = rec.GetProperty("title").GetString();
                    var detail = rec.GetProperty("detail").GetString();
                    _staffAdviceMap[key] = $"{title}\n{detail}";
                }
            }
            if (_staffList.Items.Count > 0 && _staffList.SelectedIndex < 0)
                _staffList.SelectedIndex = 0;
            else
                ShowSelectedStaffAdvice();

            // Auto-focus tabs
            // 0 Обзор, 1 Сейчас, 2 Состав, 3 Почта, 4 Чат, 5 Скаутинг, 6 Трансферы, 7 Штат, 8 Спонсоры, 9 Бюджет, 10 Карты, 11 Матч
            if (focusTab == "match" && forceMatch)
            {
                _tabs.SelectedIndex = 11;
                Show();
                BringToFront();
            }
            else if (focusTab == "maps" || focusTab == "tactics" || focusTab == "tournament")
            {
                _tabs.SelectedIndex = 10;
                Show();
                BringToFront();
            }
            else if (focusTab == "now")
            {
                _tabs.SelectedIndex = 1;
                Show();
                BringToFront();
            }
            else if (focusTab == "chat")
            {
                _tabs.SelectedIndex = 4;
                Show();
                BringToFront();
                _status.Text = $"{team} · новый разговор · {DateTime.Now:HH:mm:ss}";
                _status.ForeColor = Color.FromArgb(255, 210, 100);
            }
            else if (focusTab == "transfer")
            {
                _tabs.SelectedIndex = 6;
                Show();
                BringToFront();
                _status.Text = $"{team} · трансферы · {DateTime.Now:HH:mm:ss}";
                _status.ForeColor = Color.FromArgb(255, 210, 100);
            }
            else if (focusTab == "mail" || (focusTab == "auto" && mailChanged))
            {
                _tabs.SelectedIndex = 3; // Почта
                Show();
                BringToFront();
                _status.Text = $"{team} · новое письмо · {DateTime.Now:HH:mm:ss}";
                _status.ForeColor = Color.FromArgb(255, 210, 100);
            }
        }
        catch (Exception ex)
        {
            SetColored(_overview, "JSON parse error:\n" + ex.Message + "\n\n" + raw);
            _status.Text = "Ошибка JSON";
            _status.ForeColor = Color.FromArgb(255, 120, 100);
        }
    }

    private void ShowSelectedRosterAdvice()
    {
        if (_rosterList.SelectedItem is not string line)
            return;
        if (line.StartsWith("▸ Команда"))
        {
            if (_rosterAdviceMap.TryGetValue("__team__", out var teamAdvice))
                SetColored(_rosterAdvice, teamAdvice);
            else
                SetColored(_rosterAdvice, "Нет обзора команды. Нажми «Обновить».");
            return;
        }
        // "nick  ★основа  Rifler ..." — nick is first token
        var nick = line.Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries)[0].Trim();
        if (_rosterAdviceMap.TryGetValue(nick, out var advice))
            SetColored(_rosterAdvice, advice);
        else
            SetColored(_rosterAdvice, $"Нет совета для {nick}. Нажми «Обновить».");
    }

    private void ShowSelectedStaffAdvice()
    {
        if (_staffList.SelectedItem is not string line)
            return;
        var name = line.Split('·')[0].Trim();
        if (_staffAdviceMap.TryGetValue(name, out var advice))
            SetColored(_staffAdvice, advice);
        else
            SetColored(_staffAdvice, $"Нет совета для {name}.");
    }

    private static string SectionText(JsonElement root, string key)
    {
        if (!root.TryGetProperty("sections", out var sections)) return "";
        if (!sections.TryGetProperty(key, out var arr) || arr.ValueKind != JsonValueKind.Array)
            return "";
        var sb = new StringBuilder();
        AppendRecs(sb, arr);
        return sb.ToString();
    }

    private static void AppendSection(StringBuilder sb, JsonElement root, string key)
    {
        if (!root.TryGetProperty("sections", out var sections)) return;
        if (!sections.TryGetProperty(key, out var arr)) return;
        AppendRecs(sb, arr);
    }

    private static void AppendRecs(StringBuilder sb, JsonElement arr)
    {
        foreach (var rec in arr.EnumerateArray())
        {
            var prio = rec.GetProperty("priority").GetString() ?? "low";
            var mark = prio == "high" ? "[!]" : prio == "medium" ? "[~]" : "[.]";
            var title = rec.GetProperty("title").GetString();
            var detail = rec.TryGetProperty("detail", out var d) ? d.GetString() : "";
            sb.AppendLine($"{mark} {title}");
            if (!string.IsNullOrWhiteSpace(detail))
            {
                // Preserve multi-line details (roster overview / plan)
                foreach (var line in detail.Replace("\r\n", "\n").Split('\n'))
                    sb.AppendLine(string.IsNullOrWhiteSpace(line) ? "" : $"  {line}");
            }
            sb.AppendLine();
        }
    }

    private static string? RunPython(string workDir, string argsTail)
    {
        var python = FindPython();
        if (python == null)
            return JsonSerializer.Serialize(new { ok = false, error = "Python не найден" });

        if (!Directory.Exists(workDir) || !File.Exists(Path.Combine(workDir, "em_assistant", "main.py")))
            return JsonSerializer.Serialize(new { ok = false, error = "em-assistant не найден: " + workDir });

        var psi = new ProcessStartInfo
        {
            FileName = python,
            Arguments = $"-m em_assistant.main {argsTail}",
            WorkingDirectory = workDir,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };

        using var proc = Process.Start(psi);
        if (proc == null)
            return JsonSerializer.Serialize(new { ok = false, error = "Не удалось запустить Python" });

        var stdout = proc.StandardOutput.ReadToEnd();
        var stderr = proc.StandardError.ReadToEnd();
        proc.WaitForExit(120_000);

        if (proc.ExitCode != 0 && string.IsNullOrWhiteSpace(stdout))
            return JsonSerializer.Serialize(new { ok = false, error = stderr.Trim() });

        return stdout.Trim();
    }

    private static string? FindPython()
    {
        foreach (var name in new[] { "python", "python3", "py" })
        {
            try
            {
                var psi = new ProcessStartInfo(name, "--version")
                {
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    CreateNoWindow = true,
                };
                using var p = Process.Start(psi);
                if (p == null) continue;
                p.WaitForExit(5000);
                if (p.ExitCode == 0) return name;
            }
            catch { /* next */ }
        }
        return null;
    }

    private static void SetColored(RichTextBox box, string text)
    {
        box.Clear();
        if (string.IsNullOrWhiteSpace(text))
        {
            box.Text = "(пусто)";
            return;
        }

        foreach (var raw in text.Replace("\r\n", "\n").Split('\n'))
        {
            var color = Color.FromArgb(220, 224, 230);
            if (raw.Contains("[!]")) color = Color.FromArgb(255, 120, 100);
            else if (raw.Contains("[~]")) color = Color.FromArgb(255, 210, 100);
            else if (raw.StartsWith("---") || raw.StartsWith("===")) color = Color.FromArgb(70, 210, 170);
            else if (raw.StartsWith("  ")) color = Color.FromArgb(170, 178, 188);

            box.SelectionStart = box.TextLength;
            box.SelectionLength = 0;
            box.SelectionColor = color;
            box.AppendText(raw + "\n");
        }

        box.SelectionStart = 0;
        box.ScrollToCaret();
    }

    private void CheckParentAlive()
    {
        // Prefer explicit parent PID from plugin; else watch EsportsManager.exe
        if (_parentPid is int pid && pid > 0)
        {
            try
            {
                using var p = Process.GetProcessById(pid);
                if (!p.HasExited)
                    return;
            }
            catch (ArgumentException)
            {
                // Process gone
            }
            catch
            {
                return;
            }

            ExitBecauseParentGone();
            return;
        }

        // Standalone launch without --parent-pid: if game was up and then gone, stay;
        // only auto-exit when we previously saw the game (set on first sight).
        try
        {
            var games = Process.GetProcessesByName("EsportsManager");
            var alive = false;
            foreach (var g in games)
            {
                try
                {
                    if (!g.HasExited) { alive = true; break; }
                }
                finally { g.Dispose(); }
            }
            if (alive)
                _sawGameProcess = true;
            else if (_sawGameProcess)
                ExitBecauseParentGone();
        }
        catch { /* ignore */ }
    }

    private bool _sawGameProcess;

    private void ExitBecauseParentGone()
    {
        if (_forceExit || IsDisposed)
            return;
        _forceExit = true;
        try { _parentWatchTimer?.Stop(); } catch { /* ignore */ }
        try { _pollTimer.Stop(); } catch { /* ignore */ }
        // Real exit — do not Hide() like the X button
        Close();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        // X / hide only when user closes while game still running
        if (!_forceExit && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            Hide();
            return;
        }
        try { _parentWatchTimer?.Stop(); } catch { /* ignore */ }
        base.OnFormClosing(e);
    }
}
