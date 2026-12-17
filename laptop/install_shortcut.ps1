# Points the "Jarvis" shortcuts (Desktop, Start menu and the pinned taskbar icon) at this folder.
# Run once after moving or cloning:  powershell -ExecutionPolicy Bypass -File install_shortcut.ps1
# Uses the Python in .venv next to this script (a real venv, or a link to an existing one).
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$pyw  = Join-Path $here ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) { throw "No Python found at $pyw - create .venv first (see README)" }
$app  = Join-Path $here "jarvis_app.py"
$icon = Join-Path $here "jarvis.ico"
$sh = New-Object -ComObject WScript.Shell

Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
[StructLayout(LayoutKind.Sequential, Pack=4)] public struct PKEY { public Guid fmtid; public uint pid; }
[StructLayout(LayoutKind.Explicit)] public struct PV { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; }
[ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IPropertyStore { int GetCount(out uint c); int GetAt(uint i, out PKEY k); int GetValue(ref PKEY k, out PV v); int SetValue(ref PKEY k, ref PV v); int Commit(); }
[ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IPersistFile { int GetClassID(out Guid g); [PreserveSig] int IsDirty(); int Load([MarshalAs(UnmanagedType.LPWStr)] string f, uint m); int Save([MarshalAs(UnmanagedType.LPWStr)] string f, bool r); int SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string f); int GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string f); }
[ComImport, Guid("00021401-0000-0000-C000-000000000046")] public class CShellLink {}
public static class Aumid {
  public static void Set(string lnk, string id) {
    var link = new CShellLink();
    ((IPersistFile)link).Load(lnk, 2);
    var store = (IPropertyStore)link;
    var key = new PKEY { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
    var v = new PV { vt = 31, p = Marshal.StringToCoTaskMemUni(id) };
    store.SetValue(ref key, ref v); store.Commit();
    ((IPersistFile)link).Save(lnk, true);
    Marshal.FreeCoTaskMem(v.p);
  }
}
"@

$pinned = Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
$places = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"), $pinned)
$done = 0
foreach ($dir in $places) {
    if (-not (Test-Path $dir)) { continue }
    $p = Join-Path $dir "Jarvis.lnk"
    $isPinned = ($dir -eq $pinned)
    if ($isPinned -and -not (Test-Path $p)) { continue }        # only update a pinned icon that exists
    if (($dir -eq [Environment]::GetFolderPath("Desktop")) -and -not (Test-Path $p)) { continue }
    $l = $sh.CreateShortcut($p)
    $l.TargetPath = $pyw; $l.Arguments = "`"$app`""; $l.WorkingDirectory = $here
    $l.IconLocation = "$icon,0"; $l.Description = "Jarvis"
    $l.Save()
    try { [Aumid]::Set($p, "Karat.Jarvis") } catch { Write-Host "taskbar id not set: $_" }
    Write-Host "Updated $p"; $done++
}
Write-Host "DONE ($done shortcut(s)). Close Jarvis and open it again from the taskbar."
