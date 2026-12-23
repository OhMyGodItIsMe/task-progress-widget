# Installs the Claude progress widget for the current Windows user.
# Run it through install.bat (double-click), or:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1
# Optional: -ClaudeHome <folder> installs somewhere other than ~\.claude
# (used for testing). Nothing is removed or changed until the new files and
# Claude's settings have both been checked.

param([string]$ClaudeHome = (Join-Path $env:USERPROFILE ".claude"),
      [switch]$NoShortcuts, [switch]$NoLaunch, [switch]$NoTerminalHooks,
      # Run by the widget's "Update now". Upgrading over an existing install
      # always keeps the person's earlier choices (shortcuts, terminal hooks);
      # -RestoreDefaults turns everything back on instead.
      [switch]$Update, [switch]$RestoreDefaults)

$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 otherwise writes arrays as {"value": [...], "Count": n}.
Remove-TypeData System.Array -ErrorAction SilentlyContinue
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $here "task-progress-bar"
$dest = Join-Path $ClaudeHome "mods\task-progress-bar"
$settings = Join-Path $ClaudeHome "settings.json"
$pluginDir = "~/.claude/mods/task-progress-bar"
if ($ClaudeHome -ne (Join-Path $env:USERPROFILE ".claude")) { $pluginDir = $dest }

function Say($text) { Write-Host $text }

Say ""
Say "Installing the Claude progress widget..."
Say ""

# 1. The widget: the ready-made .exe from the release download, or else
#    Python with tkinter (the widget's window toolkit).
$hasExe = Test-Path (Join-Path $src "widget\TaskProgressWidget.exe")
$pyOk = $hasExe
if ($hasExe) { Say "[ok] Using the included TaskProgressWidget.exe (no Python needed)" }
foreach ($py in @("py", "python")) {
    if ($pyOk) { break }
    try {
        $pyArgs = @("-c", "import tkinter")
        if ($py -eq "py") { $pyArgs = @("-3") + $pyArgs }
        & $py @pyArgs 2>$null
        if ($LASTEXITCODE -eq 0) { $pyOk = $true; break }
    } catch { }
}
if (-not $pyOk) {
    Say "Python 3 was not found (or it has no tkinter)."
    Say "Either download the release ZIP, which includes a ready-made .exe:"
    Say "    https://github.com/OhMyGodItIsMe/task-progress-widget/releases/latest"
    Say "or install Python from https://www.python.org/downloads/ (default options),"
    Say "then run this installer again."
    exit 1
}
if (-not $hasExe) { Say "[ok] Python found" }

# 2. Read Claude's settings first: if they can't be read, stop here, before
#    anything has been changed.
$utf8 = New-Object System.Text.UTF8Encoding($false)
$raw = $null
if (Test-Path $settings) {
    $raw = [IO.File]::ReadAllText($settings)
    try { $cfg = $raw | ConvertFrom-Json } catch {
        Say "Could not read $settings (it is not valid JSON). Nothing was changed."
        Say "Fix that file, or add this to it by hand:  `"env`": { `"CLAUDE_CODE_PLUGIN_DIRS`": `"$pluginDir`" }"
        exit 1
    }
    if ($null -eq $cfg) { $cfg = New-Object PSObject }
    if ($cfg -isnot [PSCustomObject] -or
        ($cfg.PSObject.Properties.Name -contains "env" -and $cfg.env -isnot [PSCustomObject]) -or
        ($cfg.PSObject.Properties.Name -contains "hooks" -and $cfg.hooks -isnot [PSCustomObject])) {
        Say "$settings isn't laid out the way Claude normally writes it. Nothing was changed."
        exit 1
    }
} else {
    $cfg = New-Object PSObject
}

# Our terminal hook: a command whose arguments name ...\task-progress-bar\cli\progress-hook.ps1.
function Test-OurHook($h) {
    foreach ($a in @($h.args)) {
        if ("$a" -replace '/', '\' -like '*\task-progress-bar\cli\progress-hook.ps1') { return $true }
    }
    return $false
}
$hadHooks = $false
if ($cfg.PSObject.Properties.Name -contains "hooks") {
    foreach ($ev in @($cfg.hooks.PSObject.Properties.Name)) {
        foreach ($g in @($cfg.hooks.$ev)) { if (@($g.hooks) | Where-Object { Test-OurHook $_ }) { $hadHooks = $true } }
    }
}
$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Claude Progress.lnk"
$startupLnk = Join-Path ([Environment]::GetFolderPath("Startup")) "Claude Progress Widget.lnk"
$addHooks = -not $NoTerminalHooks
$places = @()
if (-not $NoShortcuts) { $places = @($desktopLnk, $startupLnk) }
# Any upgrade keeps what the person had (also when started by an older
# widget's updater, which doesn't pass -Update): re-add only the hooks and
# shortcuts that are there now.
if (($Update -or (Test-Path $dest)) -and -not $RestoreDefaults) {
    $addHooks = $addHooks -and $hadHooks
    $places = @($places | Where-Object { Test-Path $_ })
}

# 3. Put the new files next to the old ones and check them.
$staged = "$dest.new"
$backup = "$dest.old"
if (Test-Path $staged) { Remove-Item $staged -Recurse -Force }
New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
Copy-Item $src $staged -Recurse
# The widget shows these notes after an update ("What's new").
$changelog = Join-Path $here "CHANGELOG.md"
if (Test-Path $changelog) { Copy-Item $changelog (Join-Path $staged "widget") }
foreach ($need in @(".claude-plugin\plugin.json", "hooks\hooks.json", "hooks\register.tsx",
                    "cli\progress-hook.ps1", "widget\Open Claude Progress.vbs", "widget\progress_widget.py")) {
    if (-not (Test-Path (Join-Path $staged $need))) {
        Remove-Item $staged -Recurse -Force
        throw "The download is missing $need; nothing was changed."
    }
}

# The old version will be kept here. Clear the last backup now, before the
# widget is closed; if it can't be removed, keep this one under a new name.
if (Test-Path $backup) {
    try { Remove-Item $backup -Recurse -Force -ErrorAction Stop }
    catch { $backup = "$dest.old-$(Get-Date -Format 'yyyyMMdd-HHmmss')" }
}

# 4. Close the running widget (only ours, found by its installed path).
$exePath = Join-Path $dest "widget\TaskProgressWidget.exe"
$pyPath = Join-Path $dest "widget\progress_widget.py"
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe' OR Name='TaskProgressWidget.exe'" |
    Where-Object { $_.ExecutablePath -eq $exePath -or ($_.CommandLine -and $_.CommandLine.Contains($pyPath)) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# 5. Swap: the old version becomes the backup, the new one takes its place.
#    Windows keeps a closing .exe locked for a moment, so retry briefly.
function Move-Retry($from, $to) {
    for ($i = 1; $i -le 20; $i++) {
        try { Move-Item $from $to -ErrorAction Stop; return } catch {
            if ($i -eq 20) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
}
$hadOld = Test-Path $dest
try {
    if ($hadOld) { Move-Retry $dest $backup }
    Move-Retry $staged $dest
} catch {
    if ($hadOld -and -not (Test-Path $dest) -and (Test-Path $backup)) { Move-Item $backup $dest }
    throw "Couldn't swap in the new files (is the widget still running?): $_"
}
New-Item -ItemType Directory -Force (Join-Path $ClaudeHome "task-progress") | Out-Null
Say "[ok] Files copied to $dest"
if ($hadOld) { Say "[ok] Previous version kept in $backup" }

# 6. Turn the mod on in Claude's settings, keeping every other setting.
if (-not ($cfg.PSObject.Properties.Name -contains "env")) {
    $cfg | Add-Member -NotePropertyName env -NotePropertyValue (New-Object PSObject)
}
$current = $cfg.env.PSObject.Properties["CLAUDE_CODE_PLUGIN_DIRS"]
if ($current -and $current.Value -and $current.Value -ne $pluginDir) {
    Say ""
    Say "Your Claude settings already load another mod folder:"
    Say "    $($current.Value)"
    Say "I did not change it. To use this widget too, ask Claude to add"
    Say "    $pluginDir"
    Say "to CLAUDE_CODE_PLUGIN_DIRS in $settings"
    Say ""
} else {
    if ($current) { $current.Value = $pluginDir }
    else { $cfg.env | Add-Member -NotePropertyName CLAUDE_CODE_PLUGIN_DIRS -NotePropertyValue $pluginDir }
    Say "[ok] Mod turned on (Claude desktop app)"
}

# 6b. Hooks for Claude Code in a terminal. Only our own hook entries are
# replaced; other hooks, even in the same group, are left as they are.
$hookScript = Join-Path $dest "cli\progress-hook.ps1"
$hookEvents = [ordered]@{
    UserPromptSubmit = $null; PreToolUse = "AskUserQuestion|ExitPlanMode"; PostToolUse = "*"
    TaskCreated = $null; TaskCompleted = $null; Stop = $null; SessionEnd = $null
    Notification = "permission_prompt|elicitation_dialog|agent_needs_input"
}
if (-not ($cfg.PSObject.Properties.Name -contains "hooks")) {
    $cfg | Add-Member -NotePropertyName hooks -NotePropertyValue (New-Object PSObject)
}
foreach ($ev in $hookEvents.Keys) {
    $groups = @()
    if ($cfg.hooks.PSObject.Properties.Name -contains $ev) {
        foreach ($g in @($cfg.hooks.$ev)) {
            $others = @(@($g.hooks) | Where-Object { -not (Test-OurHook $_) })
            if ($others.Count -eq @($g.hooks).Count) { $groups += $g; continue }
            if ($others.Count) { $g.hooks = $others; $groups += $g }
        }
    }
    if ($addHooks) {
        $group = [ordered]@{}
        if ($hookEvents[$ev]) { $group.matcher = $hookEvents[$ev] }
        $group.hooks = @([ordered]@{
            type = "command"; command = "powershell.exe"
            args = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $hookScript, $ev)
            async = $true
        })
        $groups += [pscustomobject]$group
    }
    if ($cfg.hooks.PSObject.Properties.Name -contains $ev) {
        if ($groups.Count) { $cfg.hooks.$ev = $groups } else { $cfg.hooks.PSObject.Properties.Remove($ev) }
    } elseif ($groups.Count) { $cfg.hooks | Add-Member -NotePropertyName $ev -NotePropertyValue $groups }
}
if (-not @($cfg.hooks.PSObject.Properties).Count) { $cfg.PSObject.Properties.Remove("hooks") }

# Write safely: a temporary file, read back, then swapped in with a backup,
# and only if Claude didn't change the settings meanwhile.
$tmp = "$settings.tmp-progress"
[IO.File]::WriteAllText($tmp, ($cfg | ConvertTo-Json -Depth 50), $utf8)
try { $null = [IO.File]::ReadAllText($tmp) | ConvertFrom-Json } catch {
    Remove-Item $tmp -Force; throw "Couldn't write Claude's settings correctly; they were not changed."
}
if ($null -ne $raw) {
    if (-not [string]::Equals([IO.File]::ReadAllText($settings), $raw, [StringComparison]::Ordinal)) {
        Remove-Item $tmp -Force
        throw "Claude changed its settings while installing; run the installer again."
    }
    [IO.File]::Replace($tmp, $settings, "$settings.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')")
} else {
    Move-Item $tmp $settings
}
if ($addHooks) { Say "[ok] Hooks added for Claude Code in a terminal" }

# 7. Desktop and startup shortcuts.
$launcher = Join-Path $dest "widget\Open Claude Progress.vbs"
if ($places.Count) {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($path in $places) {
        $lnk = $shell.CreateShortcut($path)
        $lnk.TargetPath = Join-Path $env:WINDIR "System32\wscript.exe"
        $lnk.Arguments = "`"$launcher`""
        $lnk.WorkingDirectory = Split-Path $launcher
        $lnk.IconLocation = (Join-Path $env:WINDIR "System32\imageres.dll") + ",186"
        $lnk.Description = "Open the floating Claude progress widget"
        $lnk.Save()
    }
    Say "[ok] Shortcuts updated"
}

# 8. Open the widget.
if (-not $NoLaunch) {
    Start-Process explorer.exe "`"$launcher`""
    Say "[ok] Widget opened (top-right corner of your main screen)"
}

Say ""
Say "Done. Last step: fully quit Claude and open it again."
Say "Sessions only show up in the widget after that restart."
Say ""
if ($Update) { exit 0 }
