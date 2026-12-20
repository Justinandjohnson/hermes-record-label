# Floating Windows control for the existing label service launcher.
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DataDir = $env:AI_RECORD_LABEL_DATA
if (-not $DataDir) {
    $DataDir = Join-Path $env:APPDATA "ai-record-label"
    $configFile = Join-Path $Root ".env"
    if (Test-Path -LiteralPath $configFile) {
        foreach ($line in Get-Content -LiteralPath $configFile) {
            if ($line -match '^\s*AI_RECORD_LABEL_DATA\s*=\s*(.+)\s*$') {
                $DataDir = $Matches[1].Trim().Trim('"').Trim("'")
            }
        }
    }
}
$env:AI_RECORD_LABEL_DATA = [IO.Path]::GetFullPath($DataDir)
$appMutex = [Threading.Mutex]::new($false, "Local\HermesRecordLabelOverlay")
if (-not $appMutex.WaitOne(0)) { $appMutex.Dispose(); exit 0 }

function Test-Service([string]$file, [string]$command) {
    $pidFile = Join-Path $env:AI_RECORD_LABEL_DATA $file
    if (-not (Test-Path -LiteralPath $pidFile)) { return $false }
    $serviceId = 0
    if (-not [int]::TryParse((Get-Content -LiteralPath $pidFile -Raw), [ref]$serviceId)) { return $false }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $serviceId" -ErrorAction SilentlyContinue
    return [bool]($process -and $process.CommandLine -like "*$command*" -and $process.CommandLine -like "*$Root*")
}

$form = [Windows.Forms.Form]::new()
$form.Text = "Hermes Label"
$form.ClientSize = [Drawing.Size]::new(278, 78)
$form.FormBorderStyle = [Windows.Forms.FormBorderStyle]::None
$form.TopMost = $true
$form.ShowInTaskbar = $true
$form.StartPosition = [Windows.Forms.FormStartPosition]::Manual
$form.BackColor = [Drawing.Color]::FromArgb(25, 28, 33)
$form.ForeColor = [Drawing.Color]::FromArgb(239, 242, 246)
$screen = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$form.Location = [Drawing.Point]::new($screen.Right - 298, $screen.Bottom - 98)
$cornerPath = [Drawing.Drawing2D.GraphicsPath]::new()
$cornerPath.AddArc(0, 0, 22, 22, 180, 90)
$cornerPath.AddArc(256, 0, 22, 22, 270, 90)
$cornerPath.AddArc(256, 56, 22, 22, 0, 90)
$cornerPath.AddArc(0, 56, 22, 22, 90, 90)
$cornerPath.CloseFigure()
$form.Region = [Drawing.Region]::new($cornerPath)
$cornerPath.Dispose()

$title = [Windows.Forms.Label]::new()
$title.Text = "HERMES LABEL"
$title.Font = [Drawing.Font]::new("Segoe UI", 9, [Drawing.FontStyle]::Bold)
$title.ForeColor = [Drawing.Color]::FromArgb(186, 196, 207)
$title.SetBounds(17, 13, 147, 20)
$form.Controls.Add($title)

$dot = [Windows.Forms.Label]::new()
$dot.Text = [string][char]0x25CF
$dot.Font = [Drawing.Font]::new("Segoe UI", 12)
$dot.SetBounds(15, 37, 23, 24)
$form.Controls.Add($dot)

$status = [Windows.Forms.Label]::new()
$status.Font = [Drawing.Font]::new("Segoe UI", 11, [Drawing.FontStyle]::Regular)
$status.SetBounds(38, 37, 126, 26)
$form.Controls.Add($status)

$button = [Windows.Forms.Button]::new()
$button.SetBounds(172, 16, 90, 46)
$button.Font = [Drawing.Font]::new("Segoe UI", 10, [Drawing.FontStyle]::Bold)
$button.FlatStyle = [Windows.Forms.FlatStyle]::Flat
$button.FlatAppearance.BorderSize = 0
$button.Cursor = [Windows.Forms.Cursors]::Hand
$button.ForeColor = [Drawing.Color]::FromArgb(16, 25, 23)
$buttonPath = [Drawing.Drawing2D.GraphicsPath]::new()
$buttonPath.AddArc(0, 0, 14, 14, 180, 90)
$buttonPath.AddArc(76, 0, 14, 14, 270, 90)
$buttonPath.AddArc(76, 32, 14, 14, 0, 90)
$buttonPath.AddArc(0, 32, 14, 14, 90, 90)
$buttonPath.CloseFigure()
$button.Region = [Drawing.Region]::new($buttonPath)
$buttonPath.Dispose()
$form.Controls.Add($button)
$tip = [Windows.Forms.ToolTip]::new()
$tip.SetToolTip($title, "Drag to move. Alt+F4 closes this control; label stays running.")

# The title/status area acts as a drag surface, keeping the primary control uncluttered.
$script:dragLocation = $null
$script:dragCursor = $null
foreach ($surface in @($form, $title, $dot, $status)) {
    $surface.Cursor = [Windows.Forms.Cursors]::SizeAll
    $surface.Add_MouseDown({
        param($sender, $eventArgs)
        if ($eventArgs.Button -eq [Windows.Forms.MouseButtons]::Left) {
            $script:dragLocation = $form.Location
            $script:dragCursor = [Windows.Forms.Cursor]::Position
            $sender.Capture = $true
        }
    })
    $surface.Add_MouseMove({
        if ($script:dragLocation) {
            $cursor = [Windows.Forms.Cursor]::Position
            $form.Location = [Drawing.Point]::new(
                $script:dragLocation.X + $cursor.X - $script:dragCursor.X,
                $script:dragLocation.Y + $cursor.Y - $script:dragCursor.Y)
        }
    })
    $surface.Add_MouseUp({
        param($sender, $eventArgs)
        $sender.Capture = $false
        $script:dragLocation = $null
    })
}
$script:operation = $null
$script:operationStopping = $false
$script:operationError = $false
$script:running = $false

function Update-Status {
    if ($script:operation -and -not $script:operation.HasExited) { return }
    if ($script:operation) {
        $script:operation.WaitForExit()
        $script:operationError = $script:operation.ExitCode -ne 0
        $script:operation.Dispose()
        $script:operation = $null
    }
    $api = Test-Service ".api.pid" "http_api.py"
    $watcher = Test-Service ".watcher.pid" "file_watcher.watcher"
    $script:running = $api -or $watcher
    if ($script:operationStopping -and -not $script:running) { $script:operationError = $false }
    $button.Enabled = $true
    if ($api -and $watcher) {
        $status.Text = "Active"
        $dot.ForeColor = [Drawing.Color]::FromArgb(104, 218, 174)
        $button.Text = "Stop"
        $button.BackColor = [Drawing.Color]::FromArgb(104, 218, 174)
    } elseif ($script:running) {
        $status.Text = "Partial"
        $dot.ForeColor = [Drawing.Color]::FromArgb(240, 191, 102)
        $button.Text = "Stop"
        $button.BackColor = [Drawing.Color]::FromArgb(240, 191, 102)
    } elseif ($script:operationError) {
        $status.Text = "Error"
        $dot.ForeColor = [Drawing.Color]::FromArgb(245, 147, 142)
        $button.Text = "Retry"
        $button.BackColor = [Drawing.Color]::FromArgb(245, 147, 142)
    } else {
        $status.Text = "Inactive"
        $dot.ForeColor = [Drawing.Color]::FromArgb(140, 150, 160)
        $button.Text = "Start"
        $button.BackColor = [Drawing.Color]::FromArgb(222, 230, 235)
    }
    $tip.SetToolTip($button, "API: $api | Watcher: $watcher | Logs: $env:AI_RECORD_LABEL_DATA")
}

$button.Add_Click({
    $button.Enabled = $false
    $script:operationStopping = $script:running
    $status.Text = if ($script:running) { "Stopping..." } else { "Starting..." }
    $button.Text = "Wait"
    $arguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$(Join-Path $Root 'scripts\launch.ps1')`"", "-NoApp")
    if ($script:running) { $arguments += "-Stop" }
    if (Test-Path -LiteralPath (Join-Path $Root "desktop-app\dist\index.html")) { $arguments += "-NoBuild" }
    New-Item -ItemType Directory -Force -Path $env:AI_RECORD_LABEL_DATA | Out-Null
    $script:operation = Start-Process -FilePath "powershell.exe" -ArgumentList $arguments -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $env:AI_RECORD_LABEL_DATA "overlay.stdout.log") `
        -RedirectStandardError (Join-Path $env:AI_RECORD_LABEL_DATA "overlay.stderr.log")
    $null = $script:operation.Handle
})
$timer = [Windows.Forms.Timer]::new()
$timer.Interval = 1500
$timer.Add_Tick({ Update-Status })
try {
    Update-Status
    $timer.Start()
    [Windows.Forms.Application]::Run($form)
} finally {
    $timer.Dispose()
    $appMutex.ReleaseMutex()
    $appMutex.Dispose()
}
