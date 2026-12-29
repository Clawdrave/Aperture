# Compile the patched libraries against one pinned llama.cpp tree. Run via build.ps1.
$ErrorActionPreference = 'Stop'

function Assert-Success([string]$Step) {
    if ($LASTEXITCODE) { throw "$Step failed with exit code $LASTEXITCODE." }
}

$locator = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vs) { throw 'Install the Visual Studio C++ desktop tools with CMake and Ninja.' }
& "$vs/Common7/Tools/Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
$env:PATH = "$vs/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin;$vs/Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja;$env:PATH"
$crt = Get-ChildItem "$vs/VC/Redist/MSVC" -Directory | Where-Object Name -Match '^14\.' |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (!$crt) { throw 'The MSVC runtime redistributables are missing.' }
Copy-Item "$($crt.FullName)/x64/Microsoft.VC*.CRT/*.dll" .work/stock -Force

$archive = (Resolve-Path .work/deps/source.zip).Path
if ((Get-FileHash $archive).Hash -ne '0B71927731FF0DC4D4D4F0E3815B962FEC93997029E6D80E3FDB7EB4D70AF2DD') {
    throw 'Unexpected llama.cpp archive.'
}
$variants = [ordered]@{
    decoder = @('patchcpp')
    predictor = @('patchcpp', 'apply_predictor')
    stream = @('patchcpp', 'apply_predictor', 'apply_stream')
    'stream-plus' = @('patchcpp', 'apply_predictor', 'apply_stream')
    edit = @('checkpoint_patch', 'adaptive', 'coverage', 'scores_patch')
    prism = @('prism_patch', 'replay_patch', 'observer_patch', 'transit_patch', 'stride_patch', 'flow_patch', 'ambient_patch')
}
# A short virtual path avoids embedding the caller's account name in assertions.
$letter = 90..68 | ForEach-Object { ([char]$_).ToString() + ':' } |
    Where-Object { !(Test-Path "$_\") } | Select-Object -First 1
if (!$letter) { throw 'A free temporary drive letter is needed to compile llama.cpp.' }
$work = New-Item -Type Directory -Force .work/native
subst.exe $letter $work.FullName
Assert-Success 'Mapping the temporary drive'
try {
    $source = "$letter/llama.cpp-efa8709c5421c9c9303aeab8e3a30efa5534c118"
    $options = @('-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', '-DGGML_NATIVE=OFF',
        '-DGGML_BACKEND_DL=ON', '-DGGML_CPU_ALL_VARIANTS=OFF', '-DBUILD_SHARED_LIBS=ON',
        '-DGGML_CUDA=OFF', '-DGGML_OPENMP=OFF', '-DLLAMA_BUILD_TESTS=OFF',
        '-DLLAMA_BUILD_EXAMPLES=OFF', '-DLLAMA_BUILD_UI=OFF', '-DLLAMA_USE_PREBUILT_UI=OFF',
        '-DLLAMA_OPENSSL=OFF', '-DLLAMA_BUILD_NUMBER=13145', '-DLLAMA_BUILD_COMMIT=efa8709c',
        '-DGGML_CCACHE=OFF')
    foreach ($name in $variants.Keys) {
        Write-Host "Compiling $name"
        & "$env:SystemRoot\System32\tar.exe" -xf $archive -C "$letter/"
        Assert-Success 'Extracting llama.cpp'
        foreach ($patch in $variants[$name]) {
            $flags = @()
            if ($name -eq 'stream-plus' -and $patch -eq 'apply_stream') { $flags += '--plus' }
            python -I -B -X utf8 "src/decoder/$patch.py" $source @flags
            Assert-Success "Patch $patch"
        }
        $server = $name -in 'edit','prism'
        $config = if ($server) { 'server' } else { 'library' }
        $target = if ($server) { 'llama-server-impl' } else { 'llama' }
        $build = "$letter/$config"
        # Always invalidate the touched sources. Tar restores original timestamps.
        foreach ($path in 'src/llama-moe-cache.cpp', 'src/llama-model-loader.cpp', 'src/llama-context.cpp',
            'src/llama-kv-cache.cpp', 'common/speculative.cpp', 'tools/server/server-context.cpp',
            'tools/server/server-task.cpp', 'tools/server/server-task.h') {
            (Get-Item "$source/$path").LastWriteTime = Get-Date
        }
        cmake -S $source -B $build @options "-DLLAMA_BUILD_SERVER=$server" "-DLLAMA_BUILD_COMMON=$server" "-DLLAMA_BUILD_TOOLS=$server"
        Assert-Success "Configuring $name"
        cmake --build $build --target $target --parallel
        Assert-Success "Compiling $name"
        $out = New-Item -Type Directory -Force ".work/native/$name"
        $libraries = switch ($name) {
            'prism' { 'llama.dll'; 'llama-common.dll'; 'llama-server-impl.dll' }
            'edit' { 'llama-server-impl.dll' }
            default { 'llama.dll' }
        }
        foreach ($file in $libraries) { Copy-Item "$build/bin/$file" $out.FullName -Force }
    }
} finally {
    subst.exe $letter /D
}
