$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$root = Split-Path -Parent $PSScriptRoot
$archive = Join-Path $root 'outputs/桌前灯带源码快照.zip'
$temporary = Join-Path $PSScriptRoot ('desk-light-source-' + [guid]::NewGuid().ToString('N') + '.tmp')
$files = @(
    'work/launch_desk_light.py',
    'work/jjz_light_panel.py',
    'work/try_jjz_direct.py',
    'work/probe_jjz_ble.py',
    'work/desk-light-requirements.txt',
    'work/desk-light-requirements-core.txt',
    'work/desk-light-requirements-voice.txt',
    'work/desk-light-requirements-auth.txt',
    'work/desk-light-plan.txt',
    'work/desk-light-browser/manifest.json',
    'work/desk-light-browser/bridge.js',
    'work/desk-light-browser/playback.js',
    'work/backup_desk_light.ps1',
    'work/verify_desk_light_hardware.py',
    'work/verify_desk_light_desktop.py',
    'work/desk-light-voice/command-test.wav',
    'work/desk_light/_vendor/LICENSE',
    'outputs/桌前灯带控制.cmd',
    'outputs/桌前灯带智能控制.cmd',
    'outputs/桌前灯带项目交接.txt'
)
$files += @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'desk_light') -Filter '*.py' -File |
    ForEach-Object { 'work/desk_light/' + $_.Name })
$files += @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'desk_light/_vendor') -Filter '*.py' -File |
    ForEach-Object { 'work/desk_light/_vendor/' + $_.Name })
$files += @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'test_desk_light_*.py' -File |
    ForEach-Object { 'work/' + $_.Name })

$zip = [IO.Compression.ZipFile]::Open($temporary, [IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($relative in $files) {
        $source = Join-Path $root $relative
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip, $source, $relative, [IO.Compression.CompressionLevel]::Optimal) | Out-Null
    }
} finally {
    $zip.Dispose()
}

$check = [IO.Compression.ZipFile]::OpenRead($temporary)
try {
    if ($check.Entries.Count -ne $files.Count -or
        @($check.Entries | Where-Object FullName -Match 'dpapi|auth\.json|\.onnx|settings\.json|jjz-ble-device\.txt|\.log(\.|$)').Count) {
        throw 'Archive inventory check failed.'
    }
    foreach ($entry in $check.Entries) {
        $stream = $entry.Open()
        try { $stream.CopyTo([IO.Stream]::Null) } finally { $stream.Dispose() }
    }
    Write-Output ('Verified ' + $check.Entries.Count + ' source and test files.')
} finally {
    $check.Dispose()
}

Move-Item -LiteralPath $temporary -Destination $archive -Force
Get-Item -LiteralPath $archive | Select-Object FullName, Length
