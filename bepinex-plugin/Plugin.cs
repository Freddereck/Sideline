#nullable enable
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using Il2CppInterop.Runtime.Injection;
using UnityEngine;

namespace EmAssistant;

/// <summary>
/// Launches EmAssistantOverlay.exe (WinForms lives outside BepInEx CoreCLR).
/// F8 focuses/toggles the overlay window.
/// Overlay is tied to the game PID so it exits when the game/console closes.
/// </summary>
[BepInPlugin(PluginGuid, PluginName, PluginVersion)]
public class Plugin : BasePlugin
{
    public const string PluginGuid = "com.mderick.sideline";
    public const string PluginName = "Sideline";
    public const string PluginVersion = "0.4.1";
    // Overlay picks preferred/newest save itself; do not hardcode a dead slot.
    public const string? SlotId = null;

    internal static Plugin Instance { get; private set; } = null!;

    public override void Load()
    {
        Instance = this;
        Log.LogInfo($"{PluginName} v{PluginVersion} — launching overlay · developed by mderick.dev");
        Log.LogInfo("F8 toggles Sideline overlay window.");

        EnsureOverlayRunning();

        ClassInjector.RegisterTypeInIl2Cpp<HotkeyPoller>();
        AddComponent<HotkeyPoller>();

        try
        {
            Application.quitting += (Il2CppSystem.Action)OnGameQuitting;
        }
        catch (Exception ex)
        {
            Log.LogWarning($"Could not hook Application.quitting: {ex.Message}");
        }
    }

    public override bool Unload()
    {
        try
        {
            Application.quitting -= (Il2CppSystem.Action)OnGameQuitting;
        }
        catch { /* ignore */ }

        StopOverlay();
        return true;
    }

    private static void OnGameQuitting()
    {
        StopOverlay();
    }

    internal void EnsureOverlayRunning()
    {
        try
        {
            foreach (var p in Process.GetProcessesByName("EmAssistantOverlay"))
            {
                if (!p.HasExited)
                {
                    Log.LogInfo("Overlay already running.");
                    return;
                }
            }

            var exe = FindOverlayExe();
            if (exe == null)
            {
                Log.LogError("EmAssistantOverlay.exe not found. Build overlay project and copy next to plugin.");
                return;
            }

            var parentPid = Process.GetCurrentProcess().Id;
            var args = $"--parent-pid {parentPid}";
            if (!string.IsNullOrWhiteSpace(SlotId))
                args += $" --slot {SlotId}";

            var psi = new ProcessStartInfo
            {
                FileName = exe,
                Arguments = args,
                WorkingDirectory = Path.GetDirectoryName(exe)!,
                // Detached from game process tree (avoids exit hang); overlay
                // still watches --parent-pid / EsportsManager and self-exits.
                UseShellExecute = true,
            };
            Process.Start(psi);
            Log.LogInfo($"Started overlay: {exe} (parent-pid={parentPid})");
        }
        catch (Exception ex)
        {
            Log.LogError($"Failed to start overlay: {ex.Message}");
        }
    }

    internal static void StopOverlay()
    {
        foreach (var p in Process.GetProcessesByName("EmAssistantOverlay"))
        {
            try
            {
                if (p.HasExited)
                    continue;
                // Ask politely first (overlay treats this as real exit, not hide)
                if (p.MainWindowHandle != IntPtr.Zero)
                    p.CloseMainWindow();
                if (!p.WaitForExit(1500) && !p.HasExited)
                    p.Kill(entireProcessTree: true);
            }
            catch
            {
                try { p.Kill(entireProcessTree: true); } catch { /* ignore */ }
            }
        }
    }

    internal void ToggleOverlay()
    {
        // If not running — start; if running — toggle via WM message
        var running = false;
        foreach (var p in Process.GetProcessesByName("EmAssistantOverlay"))
        {
            if (!p.HasExited)
            {
                running = true;
                break;
            }
        }

        if (!running)
            EnsureOverlayRunning();
        else
            Native.BroadcastToggle();
    }

    private static string? FindOverlayExe()
    {
        var pluginDir = Path.GetDirectoryName(System.Reflection.Assembly.GetExecutingAssembly().Location)
                        ?? Paths.PluginPath;
        var candidates = new[]
        {
            Path.Combine(pluginDir, "EmAssistantOverlay.exe"),
            Path.Combine(Paths.BepInExRootPath, "plugins", "EmAssistantPlugin", "EmAssistantOverlay.exe"),
            Path.GetFullPath(Path.Combine(Paths.BepInExRootPath, "..", "em-assistant", "overlay", "bin", "Release", "net6.0-windows", "EmAssistantOverlay.exe")),
            Path.GetFullPath(Path.Combine(Paths.BepInExRootPath, "..", "em-assistant", "overlay", "bin", "Debug", "net6.0-windows", "EmAssistantOverlay.exe")),
        };

        foreach (var c in candidates)
        {
            if (File.Exists(c))
                return c;
        }

        return null;
    }
}

public class HotkeyPoller : MonoBehaviour
{
    private void Update()
    {
        if (Input.GetKeyDown(KeyCode.F8))
            Plugin.Instance.ToggleOverlay();
    }

    private void OnDestroy()
    {
        Plugin.StopOverlay();
    }

    private void OnApplicationQuit()
    {
        Plugin.StopOverlay();
    }
}

internal static class Native
{
    private const int WmToggleMe = 0x8001;

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr FindWindow(string? lpClassName, string lpWindowName);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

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
