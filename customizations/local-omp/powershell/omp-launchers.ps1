function omp-proxy {
    try {
        $env:HTTP_PROXY="http://127.0.0.1:10090"
        $env:HTTPS_PROXY="http://127.0.0.1:10090"
        $env:ALL_PROXY="http://127.0.0.1:10090"
        $env:PI_PROXY="http://127.0.0.1:10090"

	$env:PI_NOTIFICATIONS="off"

        omp @args
    }
    finally {
        Remove-Item Env:HTTP_PROXY -ErrorAction SilentlyContinue
        Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue
        Remove-Item Env:ALL_PROXY -ErrorAction SilentlyContinue
        Remove-Item Env:PI_PROXY -ErrorAction SilentlyContinue
    }
}

function agy {
    $previousHttpProxy = $env:HTTP_PROXY
    $previousHttpsProxy = $env:HTTPS_PROXY
    $previousAllProxy = $env:ALL_PROXY
    try {
        $env:HTTP_PROXY = "socks5h://127.0.0.1:10090"
        $env:HTTPS_PROXY = $env:HTTP_PROXY
        $env:ALL_PROXY = $env:HTTP_PROXY
        & agy.exe @args
    }
    finally {
        $env:HTTP_PROXY = $previousHttpProxy
        $env:HTTPS_PROXY = $previousHttpsProxy
        $env:ALL_PROXY = $previousAllProxy
    }
}

function omp-arcueid {
    & "$HOME\.omp\profiles\arcueid\start-server.ps1"
    $oldNoProxy = $env:NO_PROXY
    try {
        $env:NO_PROXY = (@($oldNoProxy, '127.0.0.1', 'localhost') | Where-Object { $_ }) -join ','
        & omp.exe --profile arcueid --model "llama.cpp/openuncensored-qwen4-35b" --tools "read,grep,glob,edit,write,bash" @args
    } finally { $env:NO_PROXY = $oldNoProxy }
}

function omp-arcueid-log {
    Get-Content -LiteralPath "$HOME\.omp\profiles\arcueid\logs\llama-server.log" -Encoding UTF8 -Tail 30 -Wait
}
