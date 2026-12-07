# CodexMeter 만들기: 이 폴더 안에 CodexMeter.exe 를 만듭니다.
# 실행: 이 폴더에서 PowerShell 로  powershell -ExecutionPolicy Bypass -File .\build.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

# 1) 파이썬 찾기 (3.8 이상)
$python = $null
foreach ($name in 'python', 'py') {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch 'WindowsApps') { $python = $cmd.Source; break }
}
if ($name -eq 'py' -and $python) {
    $python = (& $python -3 -c "import sys; print(sys.executable)").Trim()
}
if (-not $python) { throw '파이썬을 찾지 못했어요. https://www.python.org 에서 설치한 뒤 다시 실행하세요.' }
Write-Host "파이썬: $python"

# 2) 윈도우에 들어 있는 C# 컴파일러 찾기
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw '.NET Framework 4 컴파일러(csc.exe)를 찾지 못했어요.' }

# 3) 파이썬 경로를 넣어 만들기
$source = (Get-Content -Raw -Encoding UTF8 'CodexMeter.cs').Replace('__PYTHON__', $python)
$temp = Join-Path $env:TEMP 'CodexMeter.build.cs'
[IO.File]::WriteAllText($temp, $source, (New-Object Text.UTF8Encoding $true))
$wpf = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\WPF'
& $csc /nologo /nowarn:649 /target:winexe /codepage:65001 /out:CodexMeter.exe `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
    "/r:$wpf\UIAutomationClient.dll" "/r:$wpf\UIAutomationTypes.dll" "/r:$wpf\WindowsBase.dll" `
    $temp
if ($LASTEXITCODE -ne 0) { throw '만들기에 실패했어요.' }
Remove-Item $temp
Write-Host '완료: CodexMeter.exe 를 더블클릭하면 시작돼요.'
