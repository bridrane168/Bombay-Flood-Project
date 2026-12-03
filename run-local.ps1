param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8000,

    [switch]$CheckOnly,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create .venv and install requirements.txt using the README setup commands.'
}
Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $CheckOnly) {
        $url = "http://127.0.0.1:$Port/"
        try {
            $health = [System.Net.WebRequest]::Create($url + 'api/system')
            $health.Proxy = $null
            $health.Timeout = 1500
            $reply = $health.GetResponse()
            try {
                $reader = New-Object System.IO.StreamReader($reply.GetResponseStream())
                $status = $reader.ReadToEnd() | ConvertFrom-Json
            } finally { $reply.Close() }
            if ($status.status -eq 'research_prototype' -and $status.selected_model) {
                Write-Host "Mumbai Flood Lab is already running at $url."
                if (-not $NoBrowser) { Start-Process $url }
                return
            }
        } catch [System.Net.WebException] {
            # Continue to preflight when the application cannot be reached.
        } catch [System.ArgumentException] {
            # A different service may be using this port.
        }
    }
    $preflightArgs = @()
    if (-not $CheckOnly) { $preflightArgs = @('--port', $Port) }
    & $python -B -m flood.preflight @preflightArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if ($CheckOnly) { return }

    $url = "http://127.0.0.1:$Port/"
    $server = Start-Process -FilePath $python -ArgumentList "-B -m flask --app flood.api --no-debug run --host 127.0.0.1 --port $Port --no-reload" -WindowStyle Hidden -PassThru
    try {
        $ready = $false
        $deadline = [DateTime]::UtcNow.AddSeconds(30)
        while (-not $server.HasExited -and [DateTime]::UtcNow -lt $deadline) {
            try {
                $request = [System.Net.WebRequest]::Create($url)
                $request.Proxy = $null
                $request.Timeout = 1000
                $response = $request.GetResponse()
                $response.Close()
                $ready = $true
                break
            } catch [System.Net.WebException] {
                Start-Sleep -Milliseconds 250
            }
        }
        if (-not $ready) { throw "Mumbai Flood Lab did not respond at $url. If the port is occupied, rerun with -Port 18765." }
        Write-Host "Mumbai Flood Lab is ready at $url. Keep this window open while using it."
        if (-not $NoBrowser) { Start-Process $url }
        $server.WaitForExit()
        if ($server.ExitCode -ne 0) { exit $server.ExitCode }
    } finally {
        if (-not $server.HasExited) { Stop-Process -InputObject $server }
    }
} finally {
    Pop-Location
}
