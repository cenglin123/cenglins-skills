# probe-shell-hijack.ps1 -- Read-only supplement for "no independent process" PUP.
# Covers loads that a process/ARP-only inspection cannot see:
#   1) file-association and ProgID hijack pointing a shell open verb at a user-writable binary;
#   2) shell extensions mounted on the shell (context menu, overlay icons), resolved by CLSID;
#   3) third-party modules already loaded into a host process (explorer/dllhost or a named host);
#   4) task actions whose target no longer exists.
# Pure ASCII, PowerShell 2.0 compatible, never writes to the system.
# Output tokens: '# SECTION <name>' boundaries, rows '[name] key | value', '# ITEM ERROR' lines,
# '# SECTIONS WITH ERRORS: a,b', '# NOTE ...', '# TRUNCATED ...' and '# END probe-shell-hijack'.
param(
    [string]$OutFile = '',
    [string]$HostProcesses = 'explorer,dllhost',
    [int]$MaxProgIds = 800,
    [int]$MaxExtensions = 2000,
    [int]$MaxLines = 4000,
    [int]$MaxSignatures = 60,
    [switch]$IncludeProgIdSweep,
    [switch]$Force
)
$ErrorActionPreference = 'Continue'
if (-not $OutFile) { $OutFile = Join-Path $env:TEMP 'probe-shell-hijack.txt' }
if ((Test-Path -LiteralPath $OutFile) -and -not $Force) {
    [Console]::Error.WriteLine('refusing to overwrite existing file: ' + $OutFile + ' (use -Force)')
    exit 2
}

$script:Lines = New-Object 'System.Collections.Generic.List[string]'
$script:SectionErrors = New-Object 'System.Collections.Generic.List[string]'
$script:Truncated = $false
$script:ProgIdCapped = $false
$script:ExtCapped = $false
$script:SigCount = 0
$script:SigTruncated = $false

function Add-Line([string]$Text) {
    if ($script:Lines.Count -ge $MaxLines) { $script:Truncated = $true; return }
    $script:Lines.Add($Text)
}
function Add-Final([string]$Text) { $script:Lines.Add($Text) }
function Add-Section([string]$Name) { Add-Line ''; Add-Line ('# SECTION ' + $Name) }
function Add-SectionError([string]$Name) { if (-not $script:SectionErrors.Contains($Name)) { $script:SectionErrors.Add($Name) } }

# ---------- registry readers ----------
# Software\Classes is read through the merged view (HKCR) so a user override and a machine
# registration are both visible; everything else is resolved user-first, then machine.
function Test-ClassesRelative([string]$Path) {
    return ($Path.Length -ge 16 -and $Path.Substring(0, 16).ToLowerInvariant() -eq 'software\classes')
}
function Open-ProbeKey([string]$Path) {
    if (Test-ClassesRelative $Path) {
        $rel = $Path.Substring(16).TrimStart('\')
        try { return [Microsoft.Win32.Registry]::ClassesRoot.OpenSubKey($rel) } catch { return $null }
    }
    foreach ($hive in @([Microsoft.Win32.Registry]::CurrentUser, [Microsoft.Win32.Registry]::LocalMachine)) {
        try { $k = $hive.OpenSubKey($Path) } catch { $k = $null }
        if ($k -ne $null) { return $k }
    }
    return $null
}
function Get-RegDefault([string]$Path) {
    $k = $null
    try {
        $k = Open-ProbeKey $Path
        if ($k -eq $null) { return $null }
        return [string]$k.GetValue('')
    } catch { return $null } finally { if ($k -ne $null) { $k.Close() } }
}
function Get-RegValue([string]$Path, [string]$Name) {
    $k = $null
    try {
        $k = Open-ProbeKey $Path
        if ($k -eq $null) { return $null }
        return $k.GetValue($Name)
    } catch { return $null } finally { if ($k -ne $null) { $k.Close() } }
}
function Get-RegSubKeys([string]$Path) {
    $k = $null
    try {
        $k = Open-ProbeKey $Path
        if ($k -eq $null) { return @() }
        return @($k.GetSubKeyNames())
    } catch { return @() } finally { if ($k -ne $null) { $k.Close() } }
}

# ---------- path helpers ----------
function Get-CommandTarget([string]$CommandLine) {
    if (-not $CommandLine) { return '' }
    $s = $CommandLine.Trim()
    if ($s.StartsWith('"')) {
        $end = $s.IndexOf('"', 1)
        if ($end -gt 1) { return $s.Substring(1, $end - 1) }
        return ''
    }
    $lower = $s.ToLowerInvariant()
    $idx = $lower.IndexOf('.exe')
    if ($idx -ge 0) { return $s.Substring(0, $idx + 4) }
    $parts = $s -split '\s+'
    if ($parts.Count -gt 0) { return $parts[0] }
    return ''
}

function Get-PathCandidates([string]$CommandLine) {
    # Every drive-rooted token; catches indirection where the executable is a system binary
    # but the payload lives under a profile.
    $out = @()
    if (-not $CommandLine) { return $out }
    foreach ($m in [regex]::Matches($CommandLine, '[A-Za-z]:\\[^"]+')) {
        $p = $m.Value.Trim()
        if ($p) { $out += $p }
    }
    return $out
}

function Get-ExecutableExtensions { return @('.exe', '.com', '.bat', '.cmd', '.ps1', '.vbs', '.js', '.dll') }

function Get-LolBinNames {
    return @('rundll32.exe', 'mshta.exe', 'wscript.exe', 'cscript.exe', 'powershell.exe', 'pwsh.exe', 'regsvr32.exe', 'cmd.exe', 'explorer.exe')
}

function Get-PathLeaf([string]$Path) {
    if (-not $Path) { return '' }
    $p = $Path.ToLowerInvariant()
    $pos = $p.LastIndexOf('\')
    if ($pos -ge 0) { return $p.Substring($pos + 1) }
    return $p
}

function Test-TaskIndirect([string]$Command) {
    $leaf = Get-PathLeaf $Command
    foreach ($l in @('cmd.exe', 'powershell.exe', 'pwsh.exe', 'mshta.exe', 'wscript.exe', 'cscript.exe')) {
        if ($leaf -eq $l) { return $true }
    }
    return $false
}

function Test-UserWritableTarget([string]$CommandLine) {
    # True when the command runs a binary (or a LOLBin payload) from a location a non-admin
    # user can drop files into. Program Files and Windows are privileged, except the shared
    # temp/tasks areas that are writable by everyone.
    $target = Get-CommandTarget $CommandLine
    if (-not $target) { return $false }
    $t = $target.ToLowerInvariant()
    if ($t.Contains('%')) {
        try { $t = [Environment]::ExpandEnvironmentVariables($target).ToLowerInvariant() } catch { }
    }
    if (Test-WritableLocation $t) { return $true }
    $leaf = Get-PathLeaf $t
    foreach ($lol in (Get-LolBinNames)) {
        if ($leaf -eq $lol) {
            foreach ($p in (Get-PathCandidates $CommandLine)) {
                $pl = $p.ToLowerInvariant()
                if ($pl.Contains('%')) {
                    try { $pl = [Environment]::ExpandEnvironmentVariables($p).ToLowerInvariant() } catch { }
                }
                if (Test-WritableLocation $pl) { return $true }
            }
        }
    }
    return $false
}

function Test-WritableLocation([string]$Path) {
    if (-not $Path) { return $false }
    $t = $Path.ToLowerInvariant().TrimEnd('\')
    if (-not $t) { return $false }
    if ($env:SystemRoot) {
        $sys = $env:SystemRoot.ToLowerInvariant().TrimEnd('\') + '\'
        if ($t.StartsWith($sys)) {
            # Windows\Temp and Windows\Tasks are writable by non-admins.
            if ($t.Contains('\windows\temp\') -or $t.Contains('\windows\tasks\')) { return $true }
            return $false
        }
    }
    foreach ($p in @($env:APPDATA, $env:LOCALAPPDATA, $env:TEMP, $env:USERPROFILE)) {
        if (-not $p) { continue }
        $rn = $p.ToLowerInvariant().TrimEnd('\') + '\'
        if ($t.StartsWith($rn) -or ($t + '\') -eq $rn) { return $true }
    }
    # Profile-shaped locations only: a directory merely named "desktop" under Program Files is privileged.
    if ($t.Contains('\users\')) {
        foreach ($p in @('\users\public\', '\downloads\', '\desktop\', '\appdata\')) {
            if ($t.Contains($p)) { return $true }
        }
    }
    return $false
}

function Test-IsProgIdCandidate([string]$Name) {
    if (-not $Name) { return $false }
    if ($Name.StartsWith('.')) { return $false }
    $skip = @('CLSID', 'AppID', 'Interface', 'TypeLib', 'Applications', 'SystemFileAssociations',
              'Directory', 'Folder', 'Drive', 'AllFilesystemObjects', 'DesktopBackground', 'Protocols',
              'Installer', 'Local Settings', 'Printers', 'Volatile Environment')
    foreach ($s in $skip) { if ($Name -eq $s) { return $false } }
    return $true
}

# ---------- triage helpers ----------
function Get-SignerName([string]$Subject) {
    # CN="Vendor Co., Ltd." -- take the whole quoted value, not up to the first comma.
    if (-not $Subject) { return '' }
    $m = [regex]::Match($Subject, 'CN=("([^"]+)"|([^,]+))')
    if (-not $m.Success) { return $Subject.Trim() }
    if ($m.Groups[2].Success -and $m.Groups[2].Value) { return $m.Groups[2].Value.Trim() }
    if ($m.Groups[3].Success -and $m.Groups[3].Value) { return $m.Groups[3].Value.Trim() }
    return $Subject.Trim()
}

function Get-TargetSignature([string]$Target) {
    # Triage signal only: a valid signer does not make a handler trustworthy,
    # and an unsigned handler is not proof of abuse.
    $res = @{ status = 'Unavailable'; signer = '' }
    if (-not $Target) { return $res }
    try { if (-not (Test-Path -LiteralPath $Target)) { return $res } } catch { return $res }
    $sig = $null
    try { $sig = Get-AuthenticodeSignature -LiteralPath $Target -ErrorAction Stop } catch {
        try { $sig = Get-AuthenticodeSignature -FilePath ([Management.Automation.WildcardPattern]::Escape($Target)) -ErrorAction Stop } catch { $sig = $null }
    }
    if ($sig -eq $null) { $res.status = 'Unavailable'; return $res }
    $res.status = [string]$sig.Status
    if ($sig.SignerCertificate -ne $null) { $res.signer = Get-SignerName ([string]$sig.SignerCertificate.Subject) }
    return $res
}

function Add-SignatureText([string]$Path) {
    if (-not $Path) { return '' }
    if ($script:SigCount -ge $MaxSignatures) { $script:SigTruncated = $true; return ' | sign=skipped' }
    $script:SigCount = $script:SigCount + 1
    $sig = Get-TargetSignature $Path
    $text = ' | sign=' + $sig.status
    if ($sig.signer) { $text = $text + ' signer=' + $sig.signer }
    return $text
}

function Format-Row([string]$Section, [string]$Name, [string]$Value) {
    Add-Line ('[' + $Section + '] ' + $Name + ' | ' + $Value)
}

function Format-CommandField($Group) {
    # The command line is evidence: keep the first one verbatim, and say when a group has more.
    if (-not $Group.cmd) { return '' }
    $n = @($Group.cmds).Count
    if ($n -gt 1) { return ' | cmd=' + $Group.cmd + ' (+' + ($n - 1) + ' distinct)' }
    return ' | cmd=' + $Group.cmd
}

function Add-ToGroup([hashtable]$Groups, [System.Collections.ArrayList]$Order, [string]$Exe, [string]$Ext, [string]$ProgId, [string]$Cmd) {
    $key = $Exe.ToLowerInvariant()
    if (-not $Groups.ContainsKey($key)) {
        $Groups[$key] = @{ exe = $Exe; exts = @($Ext); progids = @($ProgId); cmd = $Cmd; cmds = @($Cmd) }
        [void]$Order.Add($key)
        return
    }
    $g = $Groups[$key]
    if (-not ($g.exts -contains $Ext)) { $g.exts = @($g.exts) + $Ext }
    if (-not ($g.progids -contains $ProgId)) { $g.progids = @($g.progids) + $ProgId }
    $seenCmd = $false
    foreach ($c in $g.cmds) { if ($c -ceq $Cmd) { $seenCmd = $true; break } }
    if (-not $seenCmd) { $g.cmds = @($g.cmds) + $Cmd }
}

# ---------- 1. file association: UserChoice, merged by handler ----------
function Get-UserChoiceHijacks {
    Add-Section 'user-choice'
    $base = 'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts'
    $exts = Get-RegSubKeys $base
    if (@($exts).Count -eq 0) {
        Add-Line '# ITEM ERROR cannot enumerate FileExts for the current user'
        Add-SectionError 'user-choice'
        return
    }
    $groups = @{}; $order = New-Object System.Collections.ArrayList
    foreach ($ext in @($exts)) {
        $progId = [string](Get-RegValue ($base + '\' + $ext + '\UserChoice') 'ProgId')
        if (-not $progId) { continue }
        $cmd = Get-RegDefault ('Software\Classes\' + $progId + '\shell\open\command')
        if (-not $cmd) { continue }
        if (-not (Test-UserWritableTarget $cmd)) { continue }
        Add-ToGroup $groups $order (Get-CommandTarget $cmd) $ext $progId $cmd
    }
    $hits = 0
    foreach ($k in $order) {
        $g = $groups[$k]
        $row = 'exe=' + $g.exe + ' | exts=' + (@($g.exts) -join ',') + ' | progids=' + (@($g.progids) -join ',')
        $row = $row + (Add-SignatureText $g.exe) + (Format-CommandField $g)
        Format-Row 'user-choice' ('' + @($g.exts).Count + ' ext') $row
        $hits = $hits + 1
    }
    Add-Line ('# user-choice handler candidates: ' + $hits)
    if ($hits -gt 10) { Add-Final ('# NOTE ' + $hits + ' handlers; the probe does not rank them, triage by signer and install source') }
}

# ---------- 1b. extension class default (the other association mechanic) ----------
function Get-ExtClassHijacks {
    Add-Section 'ext-class-default'
    $names = Get-RegSubKeys 'Software\Classes'
    $visited = 0
    $groups = @{}; $order = New-Object System.Collections.ArrayList
    foreach ($name in @($names)) {
        if ($visited -ge $MaxExtensions) { $script:ExtCapped = $true; break }
        if (-not $name.StartsWith('.')) { continue }
        $visited = $visited + 1
        $progId = [string](Get-RegDefault ('Software\Classes\' + $name))
        if (-not $progId) { continue }
        $cmd = Get-RegDefault ('Software\Classes\' + $progId + '\shell\open\command')
        if (-not $cmd) { continue }
        if (-not (Test-UserWritableTarget $cmd)) { continue }
        Add-ToGroup $groups $order (Get-CommandTarget $cmd) $name $progId $cmd
    }
    $hits = 0
    foreach ($k in $order) {
        $g = $groups[$k]
        $exts = @($g.exts)
        $shown = $exts
        if ($exts.Count -gt 12) { $shown = @($exts[0..11]) + ('...+' + ($exts.Count - 12)) }
        $row = 'exe=' + $g.exe + ' | exts=' + ($shown -join ',') + ' | progids=' + (@($g.progids) -join ',')
        $row = $row + (Add-SignatureText $g.exe) + (Format-CommandField $g)
        Format-Row 'ext-class-default' ('' + $exts.Count + ' ext') $row
        $hits = $hits + 1
    }
    Add-Line ('# ext-class handler candidates: ' + $hits + ' (visited ' + $visited + ' extension keys)')
    if ($script:ExtCapped) { Add-Final ('# NOTE extension scan stopped at ' + $MaxExtensions + ' keys; rerun with a larger -MaxExtensions if needed') }
}

# ---------- 2. ProgID sweep (off by default) ----------
function Get-ProgIdHijacks {
    Add-Section 'progid-open-command'
    if (-not $IncludeProgIdSweep) {
        Add-Line '# progid sweep skipped (enable with -IncludeProgIdSweep); resolve only referenced classes instead'
        return
    }
    $names = Get-RegSubKeys 'Software\Classes'
    $visited = 0; $hits = 0
    foreach ($name in @($names)) {
        if ($visited -ge $MaxProgIds) { $script:ProgIdCapped = $true; break }
        if (-not (Test-IsProgIdCandidate $name)) { continue }
        $visited = $visited + 1
        $cmd = Get-RegDefault ('Software\Classes\' + $name + '\shell\open\command')
        if (-not $cmd) { continue }
        if (-not (Test-UserWritableTarget $cmd)) { continue }
        Format-Row 'progid-open-command' $name ($cmd + (Add-SignatureText (Get-CommandTarget $cmd)))
        $hits = $hits + 1
    }
    Add-Line ('# progid hijack candidates: ' + $hits + ' (visited ' + $visited + ')')
    if ($script:ProgIdCapped) { Add-Final ('# NOTE progid sweep stopped at ' + $MaxProgIds + ' keys; rerun with a larger -MaxProgIds if needed') }
}

# ---------- 3. shell extensions: only handlers that are actually mounted ----------
function Resolve-HandlerClsid([string]$Value, [string]$KeyName) {
    # The CLSID may be the key's default value, or the key name itself (deliberately unreadable).
    if ($Value -match '^\{[0-9A-Fa-f-]+\}$') { return $Value }
    if ($KeyName -match '^\{[0-9A-Fa-f-]+\}$') { return $KeyName }
    return ''
}

function Add-HandlerEntry([hashtable]$Seen, [System.Collections.ArrayList]$Order, [string]$Clsid, [string]$Dll, [string]$Mount, [string]$Name) {
    $key = $Clsid.ToLowerInvariant() + '|' + $Dll.ToLowerInvariant()
    if (-not $Seen.ContainsKey($key)) {
        $Seen[$key] = @{ clsid = $Clsid; dll = $Dll; mounts = @(); names = @() }
        [void]$Order.Add($key)
    }
    $e = $Seen[$key]
    if (-not ($e.mounts -contains $Mount)) { $e.mounts = @($e.mounts) + $Mount }
    if (-not ($e.names -contains $Name)) { $e.names = @($e.names) + $Name }
}

function Get-ShellExtensionHijacks {
    Add-Section 'shell-extension'
    $parents = @('*', 'Directory', 'Directory\Background', 'Folder', 'AllFilesystemObjects', 'Drive', 'DesktopBackground')
    $mounts = @('shellex\ContextMenuHandlers', 'shellex\PropertySheetHandlers', 'shellex\DragDropHandlers')
    $seen = @{}; $order = New-Object System.Collections.ArrayList
    foreach ($p in $parents) {
        foreach ($m in $mounts) {
            $base = 'Software\Classes\' + $p + '\' + $m
            foreach ($h in @(Get-RegSubKeys $base)) {
                $clsid = Resolve-HandlerClsid ([string](Get-RegDefault ($base + '\' + $h))) $h
                if (-not $clsid) { continue }
                $dll = [string](Get-RegValue ('Software\Classes\CLSID\' + $clsid + '\InprocServer32') '')
                if (-not $dll) { continue }
                if (-not (Test-UserWritableTarget ('"' + $dll + '"'))) { continue }
                Add-HandlerEntry $seen $order $clsid $dll ($p + '\' + $m) $h
            }
        }
    }
    $overlay = 'Software\Microsoft\Windows\CurrentVersion\Explorer\ShellIconOverlayIdentifiers'
    foreach ($o in @(Get-RegSubKeys $overlay)) {
        $clsid = Resolve-HandlerClsid ([string](Get-RegDefault ($overlay + '\' + $o))) $o
        if (-not $clsid) { continue }
        $dll = [string](Get-RegValue ('Software\Classes\CLSID\' + $clsid + '\InprocServer32') '')
        if (-not $dll) { continue }
        if (-not (Test-UserWritableTarget ('"' + $dll + '"'))) { continue }
        Add-HandlerEntry $seen $order $clsid $dll 'ShellIconOverlayIdentifiers' $o
    }
    $hits = 0
    foreach ($key in $order) {
        $e = $seen[$key]
        $mounts = @($e.mounts)
        $shown = $mounts
        if ($mounts.Count -gt 4) { $shown = @($mounts[0..3]) + ('...+' + ($mounts.Count - 4)) }
        $row = $e.clsid + ' -> ' + $e.dll + ' | mounts=' + ($shown -join ',')
        $row = $row + (Add-SignatureText $e.dll)
        Format-Row 'shell-extension' (([string](@($e.names)[0])).Trim()) $row
        $hits = $hits + 1
    }
    Add-Line ('# shell extension candidates: ' + $hits)
}

# ---------- 4. host process modules ----------
# Thin providers so a fixture can substitute them without touching the real system APIs.
function Get-ProbeProcesses([string]$Name) { return @(Get-Process -Name $Name -ErrorAction SilentlyContinue) }
function Get-TaskFiles {
    # Returns @{ Files; Errors; Root } or $null when the store itself is unreadable.
    $root = Join-Path $env:SystemRoot 'System32\Tasks'
    if (-not (Test-Path -LiteralPath $root)) { return $null }
    $errs = @()
    $files = @(Get-ChildItem $root -Force -Recurse -ErrorAction SilentlyContinue -ErrorVariable +errs)
    return @{ Files = $files; Errors = @($errs).Count; Root = $root }
}
function Read-TaskText([string]$Path) { return [IO.File]::ReadAllText($Path) }

function Get-HostModuleHijacks {
    Add-Section 'host-modules'
    foreach ($name in @($HostProcesses -split ',')) {
        $n = $name.Trim()
        if (-not $n) { continue }
        $procs = @()
        try { $procs = @(Get-ProbeProcesses $n) } catch {
            Add-Line ('# ITEM ERROR cannot query process: ' + $n + ' :: ' + $_.Exception.Message)
            Add-SectionError 'host-modules'
            continue
        }
        if ($procs.Count -eq 0) { Add-Line ('# host not running: ' + $n); continue }
        foreach ($p in $procs) {
            $modules = $null
            try { $modules = @($p.Modules) } catch {
                Add-Line ('# ITEM ERROR cannot read modules: ' + $n + ' pid=' + $p.Id + ' :: ' + $_.Exception.Message)
                Add-SectionError 'host-modules'
                continue
            }
            # A running process always has modules. A failed read can surface as an empty collection or as an
            # ErrorRecord in the pipeline, so require at least one real module object before trusting the result.
            $hasModule = $false
            foreach ($m in $modules) {
                if ($m -is [System.Diagnostics.ProcessModule]) { $hasModule = $true; break }
            }
            if (-not $hasModule) {
                Add-Line ('# ITEM ERROR cannot read modules: ' + $n + ' pid=' + $p.Id + ' :: empty or non-module result (read denied or truncated)')
                Add-SectionError 'host-modules'
                continue
            }
            $suspect = 0
            foreach ($m in $modules) {
                $path = ''
                try { $path = [string]$m.FileName } catch { }
                if (-not $path) { continue }
                if (Test-WritableLocation $path) {
                    Format-Row 'host-modules' ($n + ' pid=' + $p.Id) ($path + (Add-SignatureText $path))
                    $suspect = $suspect + 1
                }
            }
            Add-Line ('# host ' + $n + ' pid=' + $p.Id + ' modules=' + $modules.Count + ' suspects=' + $suspect)
        }
    }
}

# ---------- 5. orphan task actions ----------
function Test-TaskTargetToken([string]$Token) {
    # An action target, not an argument: drive-rooted and carrying an executable extension.
    if ($Token -notmatch '^[A-Za-z]:\\') { return $false }
    $leaf = Get-PathLeaf $Token
    foreach ($e in (Get-ExecutableExtensions)) { if ($leaf.EndsWith($e)) { return $true } }
    return $false
}

function Get-TaskActions([string]$Text) {
    # Parse the task XML with an explicit safety boundary (no DTD, no external resolver): the script may
    # run under .NET 2.0, whose defaults do not include the newer protections.
    # Only real task actions are collected: Task/Actions/Exec in any namespace prefix, not any nested <Exec>.
    $res = @{ actions = @(); error = '' }
    if (-not $Text) { $res.error = 'empty task file'; return $res }
    $reader = $null
    $doc = New-Object System.Xml.XmlDocument
    try {
        $settings = New-Object System.Xml.XmlReaderSettings
        $settings.ProhibitDtd = $true
        $settings.XmlResolver = $null
        $reader = [System.Xml.XmlReader]::Create((New-Object System.IO.StringReader($Text)), $settings)
        $doc.Load($reader)
    } catch {
        $res.error = $_.Exception.Message
        return $res
    } finally {
        if ($reader -ne $null) { try { $reader.Close() } catch { } }
    }
    # Anchor at the document root: a nested element that merely reuses the name Task/Actions/Exec
    # (for example under Data with an external namespace) is not an action list.
    $rootTask = $doc.SelectSingleNode("/*[local-name()='Task' and (namespace-uri()='' or namespace-uri()='http://schemas.microsoft.com/windows/2004/02/mit/task')]")
    if ($rootTask -eq $null) { $res.error = 'unexpected task document root'; return $res }
    $nodes = $rootTask.SelectNodes("*[local-name()='Actions']/*[local-name()='Exec']")
    $actions = @()
    foreach ($n in $nodes) {
        $cmd = ''
        $arg = ''
        $c = $n.SelectSingleNode("*[local-name()='Command']")
        if ($c -ne $null) { $cmd = [string]$c.InnerText }
        $a = $n.SelectSingleNode("*[local-name()='Arguments']")
        if ($a -ne $null) { $arg = [string]$a.InnerText }
        if ($cmd -or $arg) { $actions += @{ cmd = $cmd.Trim(); args = $arg } }
    }
    $res.actions = $actions
    return $res
}

function Get-ArgumentTokens([string]$Text) {
    # Quoted segments stay one token so a path with spaces is not truncated. cmd.exe escapes a quote by
    # doubling it, so collapse doubled quotes before splitting.
    $out = @()
    if (-not $Text) { return $out }
    $t0 = $Text
    if ($t0.Contains('""')) { $t0 = $t0.Replace('""', '"') }
    foreach ($m in [regex]::Matches($t0, '"([^"]*)"|([^\s]+)')) {
        $t = ''
        if ($m.Groups[1].Success) { $t = $m.Groups[1].Value } else { $t = $m.Groups[2].Value }
        $t = $t.TrimEnd('"', ',', ';')
        if ($t) { $out += $t }
    }
    return $out
}

function Get-OrphanTaskActions {
    Add-Section 'orphan-task-actions'
    $store = Get-TaskFiles
    if ($store -eq $null) {
        Add-Line '# ITEM ERROR tasks directory not readable'
        Add-SectionError 'orphan-task-actions'
        return
    }
    $files = @($store.Files)
    $root = [string]$store.Root
    if ($files.Count -eq 0) {
        Add-Line '# ITEM ERROR no task files enumerated (empty store or permission)'
        Add-SectionError 'orphan-task-actions'
        return
    }
    if ([int]$store.Errors -gt 0) {
        Add-Line ('# ITEM ERROR partial task enumeration: ' + [int]$store.Errors + ' path(s) unreadable; coverage incomplete')
        Add-SectionError 'orphan-task-actions'
    }
    $hits = 0; $unreadable = 0; $skippedVar = 0
    foreach ($f in $files) {
        if ($f -is [IO.DirectoryInfo]) { continue }
        $fullName = [string]$f.FullName
        $rel = $f.Name
        # Normalise both sides first: the store may be reached through an 8.3 short name while FullName
        # comes back long, and a subfolder may itself be called Tasks.
        try {
            $full = [IO.Path]::GetFullPath($fullName)
            $rootFull = $root
            try { $ri = Get-Item -LiteralPath $root -ErrorAction Stop; if ($ri -ne $null) { $rootFull = [string]$ri.FullName } } catch { }
            $rootFull = [IO.Path]::GetFullPath($rootFull)
            if ($full.Length -gt $rootFull.Length -and $full.Substring(0, $rootFull.Length) -ieq $rootFull) {
                $rel = $full.Substring($rootFull.Length).TrimStart('\')
            } else {
                $i = $full.ToLowerInvariant().IndexOf('\tasks\')
                if ($i -ge 0) { $rel = $full.Substring($i + 7) }
            }
        } catch { }
        $text = $null
        try { $text = Read-TaskText $f.FullName } catch { $unreadable = $unreadable + 1; continue }
        if (-not $text) { $unreadable = $unreadable + 1; continue }
        $parsed = Get-TaskActions $text
        if ($parsed.error) { $unreadable = $unreadable + 1; continue }
        $actions = @($parsed.actions)
        $found = @{}
        foreach ($act in $actions) {
            $cmd = [string]$act.cmd
            if ($cmd) {
                if ($cmd.Contains('%')) { $skippedVar = $skippedVar + 1 }
                elseif (Test-TaskTargetToken $cmd) { $found[$cmd.ToLowerInvariant()] = $cmd }
            }
            # Arguments belong to this action only, and only when that action is an indirection host.
            if ($cmd -and (Test-TaskIndirect $cmd) -and $act.args) {
                foreach ($tok in (Get-ArgumentTokens ([string]$act.args))) {
                    $t = $tok
                    if ($t.Contains('%')) {
                        try { $t = [Environment]::ExpandEnvironmentVariables($t) } catch { }
                        if ($t.Contains('%')) { $skippedVar = $skippedVar + 1; continue }
                    }
                    if (Test-TaskTargetToken $t) { $found[$t.ToLowerInvariant()] = $t }
                }
            }
        }
        foreach ($k in $found.Keys) {
            $c = $found[$k]
            if (Test-Path -LiteralPath $c) { continue }
            Format-Row 'orphan-task' $rel $c
            $hits = $hits + 1
        }
    }
    Add-Line ('# orphan task actions: ' + $hits + ' (skipped-with-variable ' + $skippedVar + ')')
    if ($unreadable -gt 0) {
        Add-Line ('# ITEM ERROR tasks unreadable: ' + $unreadable + ' of ' + $files.Count)
        Add-SectionError 'orphan-task-actions'
    }
}

function Complete-Output([string]$Path) {
    # Closing markers bypass the line budget so a truncated evidence file still says it is truncated.
    if ($script:SigTruncated) { Add-Final ('# NOTE signature checks truncated at ' + $MaxSignatures) }
    if ($script:SectionErrors.Count -gt 0) { Add-Final ('# SECTIONS WITH ERRORS: ' + (@($script:SectionErrors) -join ',')) }
    if ($script:Truncated) { Add-Final ('# TRUNCATED at ' + $MaxLines + ' lines; remaining sections were cut') }
    Add-Final '# END probe-shell-hijack'
    try {
        [IO.File]::WriteAllText($Path, ($script:Lines -join "`r`n"), (New-Object Text.UTF8Encoding($false)))
    } catch {
        [Console]::Error.WriteLine('cannot write ' + $Path + ': ' + $_.Exception.Message)
        return $false
    }
    return $true
}

# ---------- run ----------
Add-Line ('# probe-shell-hijack (read-only) computer=' + $env:COMPUTERNAME + ' user=' + $env:USERNAME + ' at=' + (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))
Add-Line '# coverage: current user hive + machine hive merged for Software\Classes; other users hives, variable-only task commands and non-Exec task actions are not covered'
Get-UserChoiceHijacks
Get-ExtClassHijacks
Get-ProgIdHijacks
Get-ShellExtensionHijacks
Get-HostModuleHijacks
Get-OrphanTaskActions

$ok = Complete-Output $OutFile
if (-not $ok) { exit 1 }
Write-Output ('saved: ' + $OutFile + ' (' + $script:Lines.Count + ' lines)')
