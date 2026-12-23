# Removes the Claude progress widget for the current Windows user.
# Run it through uninstall.bat (double-click).

param([string]$ClaudeHome = (Join-Path $env:USERPROFILE ".claude"),
      [switch]$NoShortcuts)

$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 otherwise writes arrays as {"value": [...], "Count": n}.
Remove-TypeData System.Array -ErrorAction SilentlyContinue
$dest = Join-Path $ClaudeHome "mods\task-progress-bar"
$settings = Join-Path $ClaudeHome "settings.json"
$ours = @("~/.claude/mods/task-progress-bar", $dest)

Write-Host ""
Write-Host "Removing the Claude progress widget..."

$exePath = Join-Path $dest "widget\TaskProgressWidget.exe"
$pyPath = Join-Path $dest "widget\progress_widget.py"
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe' OR Name='TaskProgressWidget.exe'" |
    Where-Object { $_.ExecutablePath -eq $exePath -or ($_.CommandLine -and $_.CommandLine.Contains($pyPath)) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

function Test-OurHook($h) {
    foreach ($a in @($h.args)) {
        if ("$a" -replace '/', '\' -like '*\task-progress-bar\cli\progress-hook.ps1') { return $true }
    }
    return $false
}

if (-not $NoShortcuts) {
    foreach ($lnk in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "Claude Progress.lnk"),
                       (Join-Path ([Environment]::GetFolderPath("Startup")) "Claude Progress Widget.lnk"))) {
        if (Test-Path $lnk) { Remove-Item $lnk -Force }
    }
}

if (Test-Path $settings) {
    $raw = [IO.File]::ReadAllText($settings)
    $cfg = $raw | ConvertFrom-Json
    $changed = $false
    $p = $null
    if ($cfg -and $cfg.env) { $p = $cfg.env.PSObject.Properties["CLAUDE_CODE_PLUGIN_DIRS"] }
    if ($p -and ($ours -contains $p.Value)) {
        $cfg.env.PSObject.Properties.Remove("CLAUDE_CODE_PLUGIN_DIRS")
        $changed = $true
    }
    # Our terminal hook entries only; other hooks, even in the same group, stay.
    if ($cfg -and $cfg.hooks) {
        foreach ($ev in @($cfg.hooks.PSObject.Properties.Name)) {
            $keep = @()
            foreach ($g in @($cfg.hooks.$ev)) {
                $others = @(@($g.hooks) | Where-Object { -not (Test-OurHook $_) })
                if ($others.Count -eq @($g.hooks).Count) { $keep += $g; continue }
                $changed = $true
                if ($others.Count) { $g.hooks = $others; $keep += $g }
            }
            if ($keep.Count) { $cfg.hooks.$ev = $keep } else { $cfg.hooks.PSObject.Properties.Remove($ev) }
        }
        if (-not @($cfg.hooks.PSObject.Properties).Count) { $cfg.PSObject.Properties.Remove("hooks") }
    }
    if ($changed -and $cfg.env -and -not @($cfg.env.PSObject.Properties).Count) {
        $cfg.PSObject.Properties.Remove("env")
    }
    if ($changed) {
        # Write safely: a temporary file, read back, then swapped in with a
        # backup, and only if Claude didn't change the settings meanwhile.
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $tmp = "$settings.tmp-progress"
        [IO.File]::WriteAllText($tmp, ($cfg | ConvertTo-Json -Depth 50), $utf8)
        try { $null = [IO.File]::ReadAllText($tmp) | ConvertFrom-Json } catch {
            Remove-Item $tmp -Force; throw "Couldn't write Claude's settings correctly; they were not changed."
        }
        if (-not [string]::Equals([IO.File]::ReadAllText($settings), $raw, [StringComparison]::Ordinal)) {
            Remove-Item $tmp -Force; throw "Claude changed its settings meanwhile; run the uninstaller again."
        }
        [IO.File]::Replace($tmp, $settings, "$settings.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')")
    }
}

$remove = @($dest, "$dest.new", (Join-Path $ClaudeHome "task-progress"),
                    (Join-Path $ClaudeHome "task-progress-widget.json"),
                    (Join-Path $ClaudeHome "task-progress-widget.log"),
                    (Join-Path $ClaudeHome "task-progress-widget-update.json"),
                    (Join-Path $ClaudeHome "task-progress-widget-update.log"))
$remove += @(Get-ChildItem (Split-Path $dest) -Directory -Filter "task-progress-bar.old*" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
foreach ($path in $remove) {
    if ($path -and (Test-Path $path)) { Remove-Item $path -Recurse -Force }
}

Write-Host "Done. Restart Claude to finish."
Write-Host ""
