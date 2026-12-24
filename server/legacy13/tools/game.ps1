# Commands to drive the client in the tests (coordinates relative to the client area of the game window).
#   game.ps1 shot [file.png] [width]       captures the window (default logs\shot.png, 960 px)
#   game.ps1 click X Y                     left click at (X, Y) of the client area at full resolution
#   game.ps1 key KEYS                      sends keys with SendKeys (e.g. "{ENTER}", "w")
#   game.ps1 hold VK MS                    holds a virtual key (e.g. 0x57 = W) for MS milliseconds
#   game.ps1 run MS                        runs forward for MS milliseconds (both mouse buttons)
#   game.ps1 size                          prints the size of the client area
param([string]$cmd = "shot", [string]$a = "", [string]$b = "")
$code = @'
using System;using System.Runtime.InteropServices;
public class G{
[DllImport("user32.dll")]public static extern bool PrintWindow(IntPtr h,IntPtr dc,uint f);
[DllImport("user32.dll")]public static extern bool GetClientRect(IntPtr h,out RECT r);
[DllImport("user32.dll")]public static extern bool ClientToScreen(IntPtr h,ref POINT p);
[DllImport("user32.dll")]public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")]public static extern bool SetCursorPos(int x,int y);
[DllImport("user32.dll")]public static extern void mouse_event(uint f,uint x,uint y,uint d,UIntPtr e);
[DllImport("user32.dll")]public static extern void keybd_event(byte vk,byte sc,uint f,UIntPtr e);
[DllImport("user32.dll")]public static extern uint MapVirtualKey(uint c,uint t);
public struct RECT{public int L,T,R,B;}
public struct POINT{public int X,Y;}}
'@
if (-not ("G" -as [type])) { Add-Type $code }
Add-Type -AssemblyName System.Drawing, System.Windows.Forms
$p = Get-Process OrderAndChaos -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $p -or $p.MainWindowHandle -eq 0) { "the game is not running"; exit 1 }
$h = $p.MainWindowHandle
$r = New-Object G+RECT; [G]::GetClientRect($h, [ref]$r) | Out-Null
switch ($cmd) {
  "size" { "$($r.R)x$($r.B)" }
  "shot" {
    $out = if ($a) { $a } else { Join-Path $PSScriptRoot "..\logs\shot.png" }
    $w = if ($b) { [int]$b } else { 960 }
    $bmp = New-Object System.Drawing.Bitmap ($r.R), ($r.B)
    $g = [System.Drawing.Graphics]::FromImage($bmp); $dc = $g.GetHdc(); [G]::PrintWindow($h, $dc, 3) | Out-Null; $g.ReleaseHdc($dc)
    $s = New-Object System.Drawing.Bitmap $bmp, $w, ([int]($w * $r.B / $r.R))
    $s.Save($out); "$out ($($r.R)x$($r.B) -> $w px)"
  }
  "click" {
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $pt = New-Object G+POINT; $pt.X = [int]$a; $pt.Y = [int]$b; [G]::ClientToScreen($h, [ref]$pt) | Out-Null
    [G]::SetCursorPos($pt.X, $pt.Y) | Out-Null; Start-Sleep -Milliseconds 80
    [G]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60; [G]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    "click at $a,$b"
  }
  "run" {
    # game.ps1 run MS: holds both mouse buttons at the centre of the screen (the hero runs forward)
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $r = New-Object G+RECT; [G]::GetClientRect($h, [ref]$r) | Out-Null
    $pt = New-Object G+POINT; $pt.X = [int]($r.R / 2); $pt.Y = [int]($r.B / 2); [G]::ClientToScreen($h, [ref]$pt) | Out-Null
    [G]::SetCursorPos($pt.X, $pt.Y) | Out-Null; Start-Sleep -Milliseconds 80
    [G]::mouse_event(0x0A, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds ([int]$a); [G]::mouse_event(0x14, 0, 0, 0, [UIntPtr]::Zero)
    "ran for $a ms"
  }
  "dclick" {
    # game.ps1 dclick X Y: double left click
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $pt = New-Object G+POINT; $pt.X = [int]$a; $pt.Y = [int]$b; [G]::ClientToScreen($h, [ref]$pt) | Out-Null
    [G]::SetCursorPos($pt.X, $pt.Y) | Out-Null; Start-Sleep -Milliseconds 80
    for ($i = 0; $i -lt 2; $i++) { [G]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 40; [G]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
    "double click at $a,$b"
  }
  "rclick" {
    # game.ps1 rclick X Y: right click
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $pt = New-Object G+POINT; $pt.X = [int]$a; $pt.Y = [int]$b; [G]::ClientToScreen($h, [ref]$pt) | Out-Null
    [G]::SetCursorPos($pt.X, $pt.Y) | Out-Null; Start-Sleep -Milliseconds 80
    [G]::mouse_event(8, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60; [G]::mouse_event(16, 0, 0, 0, [UIntPtr]::Zero)
    "right click at $a,$b"
  }
  "press" {
    # game.ps1 press X Y [MS]: holds the left button at (X, Y) for MS milliseconds (default 3500)
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $pt = New-Object G+POINT; $pt.X = [int]$a; $pt.Y = [int]$b; [G]::ClientToScreen($h, [ref]$pt) | Out-Null
    [G]::SetCursorPos($pt.X, $pt.Y) | Out-Null; Start-Sleep -Milliseconds 80
    $ms = if ($args.Count -gt 0) { [int]$args[0] } else { 3500 }
    [G]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds $ms; [G]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    "pressed $a,$b for $ms ms"
  }
  "drag" {
    # game.ps1 drag X1 Y1 X2 Y2 [MS]: drags with the left button from (X1, Y1) to (X2, Y2), holding for MS ms
    # before moving (default 400; picking up items in the windows needs more)
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $p1 = New-Object G+POINT; $p1.X = [int]$a; $p1.Y = [int]$b; [G]::ClientToScreen($h, [ref]$p1) | Out-Null
    $p2 = New-Object G+POINT; $p2.X = [int]$args[0]; $p2.Y = [int]$args[1]; [G]::ClientToScreen($h, [ref]$p2) | Out-Null
    [G]::SetCursorPos($p1.X, $p1.Y) | Out-Null; Start-Sleep -Milliseconds 80
    $hold = if ($args.Count -gt 2) { [int]$args[2] } else { 400 }
    [G]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds $hold
    for ($i = 1; $i -le 20; $i++) {
      [G]::SetCursorPos([int]($p1.X + ($p2.X - $p1.X) * $i / 20), [int]($p1.Y + ($p2.Y - $p1.Y) * $i / 20)) | Out-Null
      Start-Sleep -Milliseconds 30
    }
    Start-Sleep -Milliseconds 200; [G]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    "dragged from $a,$b to $($args[0]),$($args[1])"
  }
  "key" {
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    [System.Windows.Forms.SendKeys]::SendWait($a); "keys $a"
  }
  "hold" {
    [G]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 150
    $vk = [byte][Convert]::ToInt32($a, 16)
    $sc = [byte][G]::MapVirtualKey($vk, 0)     # scan code: without it the game ignores the key
    [G]::keybd_event($vk, $sc, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds ([int]$b); [G]::keybd_event($vk, $sc, 2, [UIntPtr]::Zero)
    "held $a for $b ms"
  }
}
