$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
& .venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --console --name publisher --collect-all imageio_ffmpeg --distpath build/sidecar --workpath build/temp --specpath build backend/main.py
if ($LASTEXITCODE) {throw '后台服务打包失败'}
$dest = Join-Path $PWD 'src-tauri\worker'
if (Test-Path -LiteralPath $dest) {
    $dir = Get-Item -LiteralPath $dest
    if ($dir.FullName -ne $dest -or $dir.LinkType -or (Get-Item src-tauri).LinkType) { throw '资源目录异常' }
    if (Get-ChildItem -LiteralPath $dest -Force | Where-Object {$_.Name -notin 'publisher.exe','_internal'}) {throw '后台资源目录含其他文件'}
    Remove-Item -LiteralPath $dest -Recurse -Force
}
Copy-Item -LiteralPath 'build\sidecar\publisher' -Destination $dest -Recurse
if ($args -notcontains '-WorkerOnly') {
    npm.cmd run package
    if ($LASTEXITCODE) {throw '桌面应用打包失败'}
}
