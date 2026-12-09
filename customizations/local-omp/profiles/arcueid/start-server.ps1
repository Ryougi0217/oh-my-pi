$ErrorActionPreference = 'Stop'
$aliasName = 'openuncensored-qwen4-35b'
$port = 39761
$base = "http://127.0.0.1:$port"
function Get-LocalJson([string]$url) {
    $req = [Net.HttpWebRequest]::Create($url)
    $req.Proxy = $null
    $req.Timeout = 2000
    $r = $req.GetResponse()
    try {
        $sr = New-Object IO.StreamReader($r.GetResponseStream())
        try { $sr.ReadToEnd() | ConvertFrom-Json } finally { $sr.Dispose() }
    } finally { $r.Dispose() }
}
if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    $list = Get-LocalJson "$base/v1/models"
    if (@($list.data.id) -contains $aliasName) { return }
    throw "Port $port is in use by a different service."
}
$lm = $null
try { $lm = Get-LocalJson 'http://127.0.0.1:1234/api/v1/models' } catch [Net.WebException] { }
if ($lm) {
    $active = $lm.models | Where-Object { $_.key -eq $aliasName -and $_.loaded_instances.Count -gt 0 }
    if ($active) { throw 'Eject openuncensored-qwen4-35b in LM Studio before starting Arcueid.' }
}
$backends = Join-Path $HOME '.lmstudio\extensions\backends'
$engine = Join-Path $backends 'llama.cpp-win-x86_64-nvidia-cuda12-avx2-2.86.1'
$vendor = Join-Path $backends 'vendor\win-llama-cuda12-vendor-v2'
$models = Join-Path $HOME '.lmstudio\models\batowski\openuncensored-qwen4-35b'
$weights = (Get-Item -LiteralPath (Join-Path $models 'OpenUncensored_Qwen4-35B-A3B-Uncensored-IQ4_XS.gguf')).FullName
$vision = (Get-Item -LiteralPath (Join-Path $models 'mmproj-OpenUncensored_Qwen4-35B-A3B-Uncensored-bf16.gguf')).FullName
$exe = (Get-Item -LiteralPath (Join-Path $engine 'llama-server.exe')).FullName
$log = Join-Path $PSScriptRoot 'logs\llama-server.log'
$argv = @('--model', ('"{0}"' -f $weights), '--mmproj', ('"{0}"' -f $vision), '--alias', $aliasName,
    '--host', '127.0.0.1', '--port', "$port", '--no-webui', '--jinja', '--lazy-mode', 'auto',
    '--log-file', ('"{0}"' -f $log), '--log-timestamps', '--log-prefix',
    '--ctx-size', '32768', '--n-gpu-layers', '999999', '--n-cpu-moe', '33', '--main-gpu', '0',
    '--ctx-checkpoints', '4', '--batch-size', '2048', '--ubatch-size', '1024', '--threads', '16',
    '--parallel', '1', '--cache-type-k', 'q8_0', '--cache-type-v', 'q8_0', '--flash-attn', 'on',
    '--kv-offload', '--kv-unified', '--load-mode', 'mmap', '--sleep-idle-seconds', '3600')
$oldPath = $env:Path
try {
    $env:Path = "$vendor;$oldPath"
    $proc = Start-Process -FilePath $exe -ArgumentList $argv -WorkingDirectory $engine -WindowStyle Hidden -PassThru
} finally { $env:Path = $oldPath }
$deadline = [DateTime]::UtcNow.AddSeconds(120)
while ([DateTime]::UtcNow -lt $deadline) {
    if ($proc.HasExited) { throw "llama-server exited ($($proc.ExitCode)). See $log" }
    try { if ((Get-LocalJson "$base/health").status -eq 'ok') { return } } catch [Net.WebException] { }
    Start-Sleep -Milliseconds 500
}
throw "llama-server did not become ready within 120 seconds. See $log"
