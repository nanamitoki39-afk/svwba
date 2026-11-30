$ErrorActionPreference = 'Stop'
$probe = $PSScriptRoot
$logs = Join-Path $probe 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$log = Join-Path $logs 'startup.log'
$progressWindow = $null

function New-EnvironmentProgress {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $form = New-Object System.Windows.Forms.Form
    $form.Text = '影之诗助手'
    $form.FormBorderStyle = 'FixedDialog'
    $form.ControlBox = $false
    $form.StartPosition = 'CenterScreen'
    $form.ClientSize = New-Object System.Drawing.Size(430, 105)

    $status = New-Object System.Windows.Forms.Label
    $status.Text = '正在准备运行环境，缺少的组件会自动下载…'
    $status.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
    $status.Location = New-Object System.Drawing.Point(14, 14)
    $status.Size = New-Object System.Drawing.Size(402, 24)
    $form.Controls.Add($status)

    $bar = New-Object System.Windows.Forms.ProgressBar
    $bar.Style = 'Marquee'
    $bar.Location = New-Object System.Drawing.Point(14, 42)
    $bar.Size = New-Object System.Drawing.Size(402, 14)
    $form.Controls.Add($bar)

    $hint = New-Object System.Windows.Forms.Label
    $hint.AutoEllipsis = $true
    $hint.Location = New-Object System.Drawing.Point(14, 66)
    $hint.Size = New-Object System.Drawing.Size(402, 25)
    $form.Controls.Add($hint)

    $form.Show()
    [System.Windows.Forms.Application]::DoEvents()
    return @{ Form = $form; Hint = $hint }
}

function Start-EnvironmentCheck([string]$Mode, [string]$OutputLog, [string]$ErrorLog) {
    $arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" {1}' -f (Join-Path $probe 'setup_env.ps1'), $Mode
    $setup = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList $arguments -WindowStyle Hidden -PassThru -RedirectStandardOutput $OutputLog -RedirectStandardError $ErrorLog
    # Windows PowerShell 5.1 needs the process handle retained before polling.
    $null = $setup.Handle
    return $setup
}

function Wait-ForSetup($Process, $Progress, [string]$StatusLog) {
    $lastRead = [DateTime]::MinValue
    while (-not $Process.HasExited) {
        [System.Windows.Forms.Application]::DoEvents()
        $now = [DateTime]::UtcNow
        if (($now - $lastRead).TotalSeconds -ge 1) {
            $lastRead = $now
            $line = [string](Get-Content -LiteralPath $StatusLog -Tail 1 -ErrorAction SilentlyContinue)
            if ($line) { $Progress.Hint.Text = $line }
        }
        Start-Sleep -Milliseconds 75
    }
    $Process.WaitForExit()
}

$handoff = $null
try {
    $quick = Start-EnvironmentCheck '-Quick' $log (Join-Path $logs 'startup-check-error.log')
    $quick.WaitForExit()
    Add-Content -LiteralPath $log -Encoding UTF8 -Value ("环境检查退出码：{0}" -f $quick.ExitCode)
    if ($quick.ExitCode -ne 0) {
        $progress = New-EnvironmentProgress
        $progressWindow = $progress.Form
        $setupLog = Join-Path $logs 'startup-environment.log'
        $setupError = Join-Path $logs 'startup-environment-error.log'
        $setup = Start-EnvironmentCheck '-Quiet' $setupLog $setupError
        Wait-ForSetup $setup $progress $setupLog
        $progressWindow.Hide()
        if ($setup.ExitCode -ne 0) {
            $detail = "环境准备失败（退出码 $($setup.ExitCode)），请运行「修复环境.bat」。"
            try {
                $tail = @()
                if (Test-Path -LiteralPath $setupLog) { $tail += Get-Content -LiteralPath $setupLog -Tail 12 -ErrorAction SilentlyContinue }
                if (Test-Path -LiteralPath $setupError) { $tail += Get-Content -LiteralPath $setupError -Tail 8 -ErrorAction SilentlyContinue }
                $text = (($tail | Where-Object { $_ -and $_.ToString().Trim() }) -join "`r`n").Trim()
                if ($text) { $detail += "`r`n`r`n" + $text }
            } catch { }
            $detail += "`r`n`r`n详细日志：$setupLog"
            throw $detail
        }
    }
    $pythonPath = Join-Path $probe 'python-path.txt'
    $python = $null
    if (Test-Path -LiteralPath $pythonPath) {
        $candidate = (Get-Content -LiteralPath $pythonPath -Raw).Trim()
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            $python = $candidate
        }
    }
    if (-not $python) { throw '没有找到刚配置的 Python，请运行修复环境.bat。' }
    $pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
    if (-not (Test-Path -LiteralPath $pythonw)) { $pythonw = $python }
    $handoff = Join-Path $logs ('.launch-' + [Guid]::NewGuid().ToString('N') + '.pending')
    [IO.File]::WriteAllBytes($handoff, [byte[]]@())
    $arguments = '"{0}" --verified --preparing-file "{1}"' -f (Join-Path $probe 'startup_bootstrap.py'), $handoff
    $consoleHost = Join-Path $probe 'svwb-console.exe'
    $child = $null
    if (Test-Path -LiteralPath $consoleHost) {
        try {
            $hostArguments = '"{0}" {1}' -f $pythonw, $arguments
            $child = Start-Process -FilePath $consoleHost -ArgumentList $hostArguments -WorkingDirectory $probe -WindowStyle Hidden -PassThru -ErrorAction Stop
        } catch {
            '启动助手程序失败，尝试使用 Python。' | Add-Content -LiteralPath $log -Encoding UTF8
        }
    }
    if (-not $child) {
        $child = Start-Process -FilePath $pythonw -ArgumentList $arguments -WorkingDirectory $probe -WindowStyle Hidden -PassThru
    }
    $null = $child.Handle
    $until = [DateTime]::UtcNow.AddSeconds(30)
    while (-not $child.HasExited -and [DateTime]::UtcNow -lt $until -and
           ([IO.FileInfo]::new($handoff)).Length -eq 0) {
        Start-Sleep -Milliseconds 45
    }
    if ($child.HasExited -and $child.ExitCode -ne 0 -and ([IO.FileInfo]::new($handoff)).Length -eq 0) {
        throw '助手启动后异常退出。详细错误在 svwb-probe\logs\console-app.log。'
    }
} catch {
    if ($progressWindow) { $progressWindow.Hide() }
    $_ | Out-String | Add-Content -LiteralPath $log -Encoding UTF8
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show(("助手未能启动：`r`n{0}`r`n`r`n日志：{1}" -f $_.Exception.Message,$log),'影之诗助手') | Out-Null
    exit 1
} finally {
    if ($progressWindow) {
        $progressWindow.Dispose()
    }
    if ($handoff) { [IO.File]::Delete($handoff) }
}
