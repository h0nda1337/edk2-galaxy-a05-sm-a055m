# Build unsigned, ARM64, QEMU-only fixtures. No installation or host changes.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$WdkRoot,
    [Parameter(Mandatory)][string]$SdkRoot,
    [string]$KitVersion = '10.0.26100.0',
    [ValidateSet('ReadOnly','Overlay')][string]$Fixture = 'ReadOnly',
    [switch]$TraceTimer,
    [switch]$ReadDma,
    [string]$OutDir
)

$ErrorActionPreference = 'Stop'
$Src = $PSScriptRoot
if ($TraceTimer -and $Fixture -ne 'Overlay') {
    throw 'Timer tracing is only available on the virtual Overlay fixture'
}
if ($ReadDma -and (!$TraceTimer -or $Fixture -ne 'Overlay')) {
    throw 'Read DMA requires the separate DMA emulator, Overlay and TraceTimer'
}
if (!$OutDir) {
    $OutDir = Join-Path $Src "..\..\build\windows\$Fixture"
}
$WdkRoot = (Resolve-Path -LiteralPath $WdkRoot).Path
$SdkRoot = (Resolve-Path -LiteralPath $SdkRoot).Path
$Wdk = "$WdkRoot\Include\$KitVersion"
$Sdk = "$SdkRoot\Include\$KitVersion"
$Wlib = "$WdkRoot\Lib\$KitVersion\km\arm64"
$Ulib = "$SdkRoot\um\arm64"
if (!(Test-Path -LiteralPath "$Ulib\kernel32.lib")) {
    $Ulib = "$SdkRoot\Lib\$KitVersion\um\arm64"
}
foreach ($file in "$Wdk\km\storport.h","$Sdk\um\Windows.h","$Wlib\storport.lib","$Ulib\kernel32.lib") {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file" }
}
$null = Get-Command clang-cl,lld-link -CommandType Application
if (Test-Path -LiteralPath $OutDir) {
    throw "Choose a new output folder. Existing path: $OutDir"
}
$Dst = (New-Item -ItemType Directory -Path $OutDir).FullName
$Pkg = (New-Item -ItemType Directory -Path "$Dst\driver").FullName
$Common = @(
    '--target=aarch64-pc-windows-msvc','/nologo','/c','/W4','/WX','/Zl','/Zp8','/O2',
    '/std:c17','/X','/D_ARM64_=1','/DARM64=1','/D_WIN32_WINNT=0x0a00','/DNTDDI_VERSION=0x0A00000C'
)
$Flags = $Common + @(
    '/GS','/D_KERNEL_MODE','/kernel','/guard:cf',
    '-imsvc',"$Wdk\km",'-imsvc',"$Wdk\km\crt",'-imsvc',"$Wdk\shared",
    '-imsvc',"$Sdk\shared",'-imsvc',"$Sdk\ucrt"
)
$LdFlags = @(
    '/nologo','/driver','/machine:arm64','/entry:GsDriverEntry','/subsystem:native,10.0',
    '/nodefaultlib','/incremental:no','/dynamicbase','/nxcompat','/release','/timestamp:0',
    '/opt:ref,icf','/integritycheck','/guard:cf','/tsaware:no','/base:0x1C0000000',
    "/libpath:$Wlib",'storport.lib','ntoskrnl.lib','bufferoverflowfastfailk.lib'
)
$Inf = "$Src\A05Lab.inf"
if ($Fixture -eq 'Overlay') {
    $Flags += '/DA05_LAB_COW=1'
    if ($TraceTimer) { $Flags += '/DA05_LAB_TIMING=1' }
    if ($ReadDma) { $Flags += '/DA05_LAB_DMA=1' }
    $Inf = "$Src\Cow\A05Lab.inf"
}

$Saved = @{}
try {
    foreach ($name in 'CL','_CL_','LINK','_LINK_','TMP','TEMP') {
        $Saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $env:TMP = $Dst
    $env:TEMP = $Dst
    $Objects = foreach ($File in 'Msdc','Scsi','Miniport') {
        & clang-cl @Flags "$Src\$File.c" "/Fo$Dst\$File.obj" | Out-Host
        if ($LASTEXITCODE) { throw "Compilation failed in $File.c" }
        "$Dst\$File.obj"
    }
    & lld-link @LdFlags @Objects "/out:$Pkg\A05Lab.sys"
    if ($LASTEXITCODE) { throw 'Driver link failed' }
    $InfLines = [IO.File]::ReadAllLines($Inf)
    if ($TraceTimer) {
        $Index = [Array]::IndexOf($InfLines,'DriverVer=01/01/2026,0.2.0.0')
        if ($Index -lt 0) { throw 'Unexpected base INF' }
        $InfLines[$Index] = 'DriverVer=01/01/2026,0.2.1.0'
        if ($ReadDma) { $InfLines[$Index] = 'DriverVer=01/01/2026,0.2.2.0' }
    }
    [IO.File]::WriteAllLines("$Pkg\A05Lab.inf", $InfLines, [Text.Encoding]::ASCII)
    Get-FileHash -LiteralPath "$Pkg\A05Lab.sys" -Algorithm SHA256
    if ($Fixture -eq 'ReadOnly') {
        $UserFlags = $Common + @(
            '-imsvc',"$Sdk\um",'-imsvc',"$Sdk\shared",'-imsvc',"$Wdk\km\crt",'-imsvc',"$Sdk\ucrt"
        )
        & clang-cl @UserFlags "$Src\Probe.c" "/Fo$Dst\Probe.obj"
        if ($LASTEXITCODE) { throw 'Probe compilation failed' }
        $UserLink = @('/nologo','/subsystem:console','/machine:arm64','/entry:start',
                      '/dynamicbase','/nxcompat','/timestamp:0','/release','/nodefaultlib')
        & lld-link @UserLink "$Dst\Probe.obj" "$Ulib\kernel32.lib" "/out:$Dst\Probe.exe"
        if ($LASTEXITCODE) { throw 'Probe link failed' }
        Get-FileHash -LiteralPath "$Dst\Probe.exe" -Algorithm SHA256
    }
} finally {
    foreach ($name in $Saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $Saved[$name], 'Process')
    }
}
