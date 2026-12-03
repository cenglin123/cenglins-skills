# Pure fixtures for scripts/probe-shell-hijack.ps1; no real registry, process or task data is read.
function Initialize-ProbeFixture {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $source 'scripts/probe-shell-hijack.ps1'), [ref]$tokens, [ref]$errors)
    foreach ($name in @('Add-Line', 'Add-Final', 'Add-Section', 'Add-SectionError', 'Format-Row', 'Format-CommandField',
                        'Get-CommandTarget', 'Get-PathCandidates', 'Get-LolBinNames', 'Get-PathLeaf', 'Test-WritableLocation',
                        'Test-UserWritableTarget', 'Test-IsProgIdCandidate', 'Get-SignerName', 'Add-SignatureText',
                        'Resolve-HandlerClsid', 'Add-ToGroup', 'Add-HandlerEntry',
                        'Test-TaskIndirect', 'Test-TaskTargetToken', 'Get-ExecutableExtensions',
                        'Get-TaskActions', 'Get-ArgumentTokens',
                        'Get-UserChoiceHijacks', 'Get-ExtClassHijacks', 'Get-ProgIdHijacks',
                        'Get-ShellExtensionHijacks', 'Get-HostModuleHijacks', 'Get-OrphanTaskActions',
                        'Complete-Output')) {
        $node = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
        . ([scriptblock]::Create($node.Extent.Text))
    }
    $script:MaxProgIds = 50
    $script:MaxExtensions = 200
    $script:MaxLines = 4000
    $script:MaxSignatures = 0
    $script:SigCount = 0
    $script:SigTruncated = $false
    $script:IncludeProgIdSweep = $false
    $script:HostProcesses = 'explorer'
    $script:Truncated = $false
    $script:ProgIdCapped = $false
    $script:ExtCapped = $false
    $script:SectionErrors = New-Object 'System.Collections.Generic.List[string]'
    $script:Lines = New-Object 'System.Collections.Generic.List[string]'
    $script:Keys = @{}
    $script:Children = @{}
}

function Set-FixtureKey([string]$Path, [string]$Default, [hashtable]$Values) {
    $script:Keys[$Path] = @{ Default = $Default; Values = $(if ($Values) { $Values } else { @{} }) }
}
function Set-FixtureChildren([string]$Path, [string[]]$Kids) { $script:Children[$Path] = $Kids }

# Replace the script's I/O readers with fixture lookups.
function Get-RegDefault([string]$Path) {
    if ($script:Keys.ContainsKey($Path)) { return $script:Keys[$Path].Default }
    return $null
}
function Get-RegValue([string]$Path, [string]$Name) {
    if (-not $script:Keys.ContainsKey($Path)) { return $null }
    if ($Name -eq '') { return $script:Keys[$Path].Default }
    return $script:Keys[$Path].Values[$Name]
}
function Get-RegSubKeys([string]$Path) {
    if ($script:Children.ContainsKey($Path)) { return $script:Children[$Path] }
    return @()
}
function Get-TargetSignature([string]$Target) { return @{ status = 'Unsigned'; signer = '' } }

Test-Case 'probe-user-writable-target-classification' {
    . Initialize-ProbeFixture
    Assert ((Get-CommandTarget '"C:\Program Files\WinRAR\WinRAR.exe" "%1"') -eq 'C:\Program Files\WinRAR\WinRAR.exe') 'Quoted command target lost'
    Assert ((Get-CommandTarget 'C:\Windows\System32\notepad.exe %1') -eq 'C:\Windows\System32\notepad.exe') 'Unquoted command target lost'
    Assert (-not (Test-UserWritableTarget '"C:\Windows\System32\notepad.exe" "%1"')) 'System binary flagged'
    Assert (-not (Test-UserWritableTarget '"C:\Program Files\WinRAR\WinRAR.exe" "%1"')) 'Program Files binary flagged'
    Assert (Test-UserWritableTarget '"C:\Users\someone\AppData\Roaming\ec\launcher.exe" "%1"') 'User-writable binary missed'
    Assert (Test-UserWritableTarget '"C:\Users\Public\tool\run.exe"') 'Users\Public binary missed'
    Assert (Test-UserWritableTarget '"C:\Windows\Temp\stage\run.exe"') 'Windows\Temp binary missed'
    Assert (-not (Test-UserWritableTarget '"C:\ProgramData2\vendor\app.exe"')) 'Sibling directory matched by prefix'
    Assert (Test-UserWritableTarget 'rundll32.exe "C:\Users\someone\AppData\Local\Temp\x\payload.dll",Start') 'LOLBin payload missed'
    Assert (-not (Test-UserWritableTarget 'rundll32.exe C:\Windows\System32\dllhost.dll,Start')) 'System LOLBin payload flagged'
}

Test-Case 'probe-user-choice-merges-handlers-for-one-launcher' {
    . Initialize-ProbeFixture
    $fe = 'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts'
    Set-FixtureChildren $fe @('.rar', '.zip', '.txt')
    foreach ($e in @('.rar', '.zip', '.txt')) { Set-FixtureChildren ($fe + '\' + $e) @('UserChoice') }
    Set-FixtureKey ($fe + '\.rar\UserChoice') '' @{ ProgId = 'Hijack.rar' }
    Set-FixtureKey ($fe + '\.zip\UserChoice') '' @{ ProgId = 'Hijack.zip' }
    Set-FixtureKey ($fe + '\.txt\UserChoice') '' @{ ProgId = 'txtfile' }
    Set-FixtureKey 'Software\Classes\Hijack.rar\shell\open\command' '"C:\Users\someone\AppData\Roaming\ec\launcher.exe" "%1"' $null
    Set-FixtureKey 'Software\Classes\Hijack.zip\shell\open\command' '"C:\Users\someone\AppData\Roaming\ec\launcher.exe" "%1"' $null
    Set-FixtureKey 'Software\Classes\txtfile\shell\open\command' '"C:\Windows\System32\NOTEPAD.EXE" "%1"' $null
    Get-UserChoiceHijacks
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('launcher.exe')) 'User-writable association not reported'
    Assert ($text.Contains('exts=.rar,.zip')) 'Two extensions were not merged into one handler row'
    Assert ($text.Contains('cmd="C:\Users\someone\AppData\Roaming\ec\launcher.exe" "%1"')) 'Verbatim command line dropped from the row'
    Assert (-not $text.Contains('.txt')) 'Benign system association reported'
}

Test-Case 'probe-progid-scan-skips-dot-and-system-roots' {
    . Initialize-ProbeFixture
    $script:IncludeProgIdSweep = $true
    Set-FixtureChildren 'Software\Classes' @('.rar', 'CLSID', 'SystemFileAssociations', 'Hijack.zip', 'Word.Document.12')
    Set-FixtureKey 'Software\Classes\Hijack.zip\shell\open\command' '"C:\Users\someone\AppData\Local\Temp\x\unzip.exe" "%1"' $null
    Set-FixtureKey 'Software\Classes\Word.Document.12\shell\open\command' '"C:\Program Files\Office\WINWORD.EXE" /n "%1"' $null
    Assert (Test-IsProgIdCandidate 'Hijack.zip') 'ProgID candidate rejected'
    Assert (-not (Test-IsProgIdCandidate '.rar')) 'Extension key treated as ProgID'
    Assert (-not (Test-IsProgIdCandidate 'CLSID')) 'Container root treated as ProgID'
    Get-ProgIdHijacks
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('unzip.exe')) 'ProgID hijack missed'
    Assert (-not $text.Contains('WINWORD')) 'Program Files handler reported'
}

Test-Case 'probe-shell-extension-resolves-guid-key-and-mounted-only' {
    . Initialize-ProbeFixture
    $base = 'Software\Classes\*\shellex\ContextMenuHandlers'
    Set-FixtureChildren $base @('Suspect', '{33333333-3333-3333-3333-333333333333}')
    Set-FixtureKey ($base + '\Suspect') '{11111111-1111-1111-1111-111111111111}' $null
    Set-FixtureKey ($base + '\{33333333-3333-3333-3333-333333333333}') '' $null
    Set-FixtureKey 'Software\Classes\CLSID\{11111111-1111-1111-1111-111111111111}\InprocServer32' 'C:\Users\someone\AppData\Roaming\ec\menu.dll' $null
    Set-FixtureKey 'Software\Classes\CLSID\{33333333-3333-3333-3333-333333333333}\InprocServer32' 'C:\Users\someone\AppData\Local\Temp\x\anon.dll' $null
    Set-FixtureKey 'Software\Classes\CLSID\{22222222-2222-2222-2222-222222222222}\InprocServer32' 'C:\Users\someone\AppData\Roaming\unmounted.dll' $null
    Get-ShellExtensionHijacks
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('menu.dll')) 'Mounted user-writable handler missed'
    Assert ($text.Contains('anon.dll')) 'CLSID-as-key-name handler missed'
    Assert (-not $text.Contains('unmounted.dll')) 'Unmounted CLSID reported'
}

Test-Case 'probe-overlay-identifiers-are-covered' {
    . Initialize-ProbeFixture
    $overlay = 'Software\Microsoft\Windows\CurrentVersion\Explorer\ShellIconOverlayIdentifiers'
    Set-FixtureChildren $overlay @(' OverlayOne')
    Set-FixtureKey ($overlay + '\ OverlayOne') '{44444444-4444-4444-4444-444444444444}' $null
    Set-FixtureKey 'Software\Classes\CLSID\{44444444-4444-4444-4444-444444444444}\InprocServer32' 'C:\Users\someone\AppData\Roaming\vendor\overlay.dll' $null
    Get-ShellExtensionHijacks
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('overlay.dll')) 'Overlay handler not resolved'
    Assert ($text.Contains('mounts=ShellIconOverlayIdentifiers')) 'Overlay mount point not recorded'
}

Test-Case 'probe-truncation-keeps-end-markers' {
    . Initialize-ProbeFixture
    $script:MaxLines = 3
    Add-Line 'a'; Add-Line 'b'; Add-Line 'c'; Add-Line 'd'
    $path = Join-Path $run ('probe-truncated-' + [guid]::NewGuid().ToString('N') + '.txt')
    Assert (Complete-Output $path) 'Complete-Output failed'
    $text = [IO.File]::ReadAllText($path)
    Assert ($script:Truncated) 'Truncation not recorded'
    Assert ($text.Contains('# TRUNCATED at 3 lines')) 'Truncation marker lost to the line budget'
    Assert ($text.Contains('# END probe-shell-hijack')) 'End marker lost to the line budget'
}

Test-Case 'probe-signature-name-keeps-quoted-cn' {
    . Initialize-ProbeFixture
    Assert ((Get-SignerName 'CN="Zhuhai Kingsoft Office Software Co., Ltd.", O=Kingsoft, C=CN') -eq 'Zhuhai Kingsoft Office Software Co., Ltd.') 'Quoted CN truncated'
    Assert ((Get-SignerName 'CN=Beijing Vendor Ltd., O=Other') -eq 'Beijing Vendor Ltd.') 'Unquoted CN with comma truncated'
    Assert ((Get-SignerName 'O=OnlyOrg') -eq 'O=OnlyOrg') 'Subject without CN lost'
    $script:MaxSignatures = 5
    function Get-TargetSignature([string]$Target) { return @{ status = 'Valid'; signer = 'Zhuhai Kingsoft Office Software Co., Ltd.' } }
    $label = Add-SignatureText 'C:\Users\someone\AppData\Local\Kingsoft\wps.exe'
    Assert ($label.Contains('Zhuhai Kingsoft Office Software Co., Ltd.')) 'Signer name truncated in the row'
}

Test-Case 'probe-host-modules-reports-unreadable-process' {
    . Initialize-ProbeFixture
    function Get-ProbeProcesses([string]$Name) { throw 'access denied' }
    Get-HostModuleHijacks
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('# ITEM ERROR cannot query process')) 'Unreadable process folded into an empty result'
    Assert ($script:SectionErrors.Contains('host-modules')) 'Read error not recorded on the section'
}

Test-Case 'probe-orphan-tasks-reports-unreadable-count' {
    . Initialize-ProbeFixture
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'TaskA'; FullName = 'x' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { throw 'denied' }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('# ITEM ERROR tasks unreadable: 1 of 1')) 'Unreadable task files folded into zero hits'
    Assert ($script:SectionErrors.Contains('orphan-task-actions')) 'Task read error not recorded'
}

Test-Case 'probe-orphan-tasks-scan-arguments-only-through-lolbins' {
    . Initialize-ProbeFixture
    $cmdTask = '<Task><Actions><Exec><Command>%SystemRoot%\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\run.bat"</Arguments></Exec></Actions></Task>'
    $copyTask = '<Task><Actions><Exec><Command>C:\Windows\System32\notepad.exe</Command><Arguments>C:\Missing\first.cmd C:\Missing\second.ps1</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'A' = $cmdTask; 'B' = $copyTask }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'A'; FullName = 'A' }, [pscustomobject]@{ Name = 'B'; FullName = 'B' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText[$Path] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('run.bat')) 'Indirect action script missed'
    Assert (-not ($text.Contains('[orphan-task] B'))) 'Plain argument list reported as an orphan action'
}

Test-Case 'probe-distinct-command-count' {
    . Initialize-ProbeFixture
    $groups = @{}; $order = New-Object System.Collections.ArrayList
    Add-ToGroup $groups $order 'C:\Users\someone\AppData\Roaming\ec\app.exe' '.a' 'P.A' 'cmd A'
    Add-ToGroup $groups $order 'C:\Users\someone\AppData\Roaming\ec\app.exe' '.b' 'P.B' 'cmd B'
    Add-ToGroup $groups $order 'C:\Users\someone\AppData\Roaming\ec\app.exe' '.c' 'P.C' 'cmd A'
    $key = 'c:\users\someone\appdata\roaming\ec\app.exe'
    $field = Format-CommandField $groups[$key]
    Assert ($field.Contains('(+1 distinct)')) ('Alternating commands counted as switches: ' + $field)
    Add-ToGroup $groups $order 'C:\Users\someone\AppData\Roaming\ec\app.exe' '.d' 'P.D' 'cmd C'
    $field2 = Format-CommandField $groups[$key]
    Assert ($field2.Contains('(+2 distinct)')) ('Distinct count wrong after a third command: ' + $field2)
}

Test-Case 'probe-complete-output-is-wired-into-the-run-block' {
    . Initialize-ProbeFixture
    $path = Join-Path $run ('probe-e2e-' + [guid]::NewGuid().ToString('N') + '.txt')
    & (Join-Path $source 'scripts/probe-shell-hijack.ps1') -OutFile $path -Force | Out-Null
    Assert (Test-Path -LiteralPath $path) 'Probe run wrote no output file (Complete-Output not wired)'
    $text = [IO.File]::ReadAllText($path)
    Assert ($text.Contains('# END probe-shell-hijack')) 'End marker missing from a real run'
    Assert ($text.Contains('# SECTION user-choice')) 'Section header missing from a real run'
}

Test-Case 'probe-orphan-tasks-expand-mixed-arguments' {
    . Initialize-ProbeFixture
    $task = '<Task><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>-File "C:\Users\someone\AppData\Roaming\ec\run.ps1" -Log "%TEMP%\a.log"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'M' = $task }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'M'; FullName = 'M' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText[$Path] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('run.ps1')) 'Action path dropped because an unrelated argument carried a variable'
}

Test-Case 'probe-distinct-count-is-case-sensitive' {
    . Initialize-ProbeFixture
    $groups = @{}; $order = New-Object System.Collections.ArrayList
    Add-ToGroup $groups $order 'C:\Users\someone\AppData\Roaming\ec\app.exe' '.a' 'P.A' '--id A'
    Add-ToGroup $groups $order 'C:\Users\someone\AppData\Roaming\ec\app.exe' '.b' 'P.B' '--id a'
    $field = Format-CommandField $groups['c:\users\someone\appdata\roaming\ec\app.exe']
    Assert ($field.Contains('(+1 distinct)')) ('Case-different commands were merged: ' + $field)
}

Test-Case 'probe-orphan-tasks-quoted-and-variable-arguments' {
    . Initialize-ProbeFixture
    $t1 = '<Task><Actions><Exec><Command>%SystemRoot%\System32\cmd.exe</Command><Arguments>/c "%TEMP%\run.ps1"</Arguments></Exec></Actions></Task>'
    $t2 = '<Task><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Test Files\deploy.cmd"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'E' = $t1; 'F' = $t2 }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'E'; FullName = 'E' }, [pscustomobject]@{ Name = 'F'; FullName = 'F' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText[$Path] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('run.ps1')) 'Quoted %TEMP% argument not expanded'
    Assert ($text.Contains('deploy.cmd')) 'Quoted path with spaces truncated'
}

Test-Case 'probe-orphan-tasks-bind-arguments-to-their-own-action' {
    . Initialize-ProbeFixture
    $task = '<Task><Actions><Exec><Command>C:\Windows\System32\notepad.exe</Command><Arguments>C:\docs\reference.ps1</Arguments></Exec><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\run.bat"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'G' = $task }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'G'; FullName = 'G' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText[$Path] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('run.bat')) 'Indirect action argument missed'
    Assert (-not ($text.Contains('reference.ps1'))) 'Argument of a non-indirect action inherited the indirect host'
}

Test-Case 'probe-host-modules-reports-module-read-failure' {
    . Initialize-ProbeFixture
    $fake = New-Object psobject
    $fake | Add-Member ScriptProperty Modules { throw 'module enumeration denied' }
    $fake | Add-Member NoteProperty Id 4242
    function Get-ProbeProcesses([string]$Name) { return @($fake) }
    Get-HostModuleHijacks
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('# ITEM ERROR cannot read modules')) 'Module read failure reported as zero suspects'
    Assert ($script:SectionErrors.Contains('host-modules')) 'Module read failure not recorded on the section'
}

Test-Case 'probe-orphan-tasks-parse-xml-not-text' {
    . Initialize-ProbeFixture
    $withId = '<Task><Actions><Exec id="A1"><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\one.bat"</Arguments></Exec><Exec id="A2"><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\two.bat"</Arguments></Exec></Actions></Task>'
    $withComment = '<Task><Actions><!-- <Exec><Command>C:\Missing\from-comment.exe</Command></Exec> --><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\three.bat"</Arguments></Exec></Actions></Task>'
    $namespaced = '<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\four.bat"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'WithId' = $withId; 'WithComment' = $withComment; 'Namespaced' = $namespaced }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'WithId'; FullName = 'C:\Windows\System32\Tasks\WithId' }, [pscustomobject]@{ Name = 'WithComment'; FullName = 'C:\Windows\System32\Tasks\WithComment' }, [pscustomobject]@{ Name = 'Namespaced'; FullName = 'C:\Windows\System32\Tasks\Namespaced' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText[(Split-Path -Leaf $Path)] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('one.bat')) 'Action carrying an id attribute was skipped'
    Assert ($text.Contains('two.bat')) 'Second id-bearing action was skipped'
    Assert ($text.Contains('three.bat')) 'Comment broke the action list'
    Assert (-not ($text.Contains('from-comment.exe'))) 'Commented-out action parsed as real'
    Assert ($text.Contains('four.bat')) 'Namespaced task elements skipped'
}

Test-Case 'probe-orphan-tasks-doubled-quote-arguments' {
    . Initialize-ProbeFixture
    $task = '<Task><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c ""C:\Test Files\deploy.cmd" "hello world""</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'DQ' = $task }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'DQ'; FullName = 'C:\Windows\System32\Tasks\DQ' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText['DQ'] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('C:\Test Files\deploy.cmd')) 'Doubled-quote command line lost its path'
    Assert ($text.Contains('[orphan-task] DQ')) 'Task name lost from the row'
}

Test-Case 'probe-orphan-tasks-report-subfolder-path-and-partial-coverage' {
    . Initialize-ProbeFixture
    $task = '<Task><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\sub.bat"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'Folder\Task1' = $task }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'Task1'; FullName = 'C:\Windows\System32\Tasks\Folder\Task1' }, [pscustomobject]@{ Name = 'Broken'; FullName = 'C:\Windows\System32\Tasks\Broken' }); Errors = 2; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) {
        $leaf = $Path.Substring('C:\Windows\System32\Tasks\'.Length)
        if ($leaf -eq 'Broken') { throw 'denied' }
        return $script:TaskText[$leaf]
    }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('[orphan-task] Folder\Task1')) 'Subfolder task reported without its relative path'
    Assert ($text.Contains('# ITEM ERROR partial task enumeration')) 'Partial enumeration not disclosed'
    Assert ($text.Contains('# ITEM ERROR tasks unreadable')) 'Unreadable file count missing'
}

Test-Case 'probe-association-row-keeps-cmd-last' {
    . Initialize-ProbeFixture
    $fe = 'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts'
    Set-FixtureChildren $fe @('.rar')
    Set-FixtureChildren ($fe + '\.rar') @('UserChoice')
    Set-FixtureKey ($fe + '\.rar\UserChoice') '' @{ ProgId = 'Hijack.rar' }
    Set-FixtureKey 'Software\Classes\Hijack.rar\shell\open\command' '"C:\Users\someone\AppData\Roaming\ec\launch.exe" /open "a | b"' $null
    Get-UserChoiceHijacks
    $row = @($script:Lines | Where-Object { $_ -like '*launch.exe*' })[0]
    Assert ($row -ne $null) 'Association row missing'
    $idxCmd = $row.IndexOf(' | cmd=')
    $idxSign = $row.IndexOf(' | sign=')
    Assert ($idxCmd -gt $idxSign) 'cmd= is not the last field of the row'
    Assert ($row.Substring($idxCmd).Contains('/open "a | b"')) 'Command with a pipe character was truncated'
}

Test-Case 'probe-task-xml-rejects-doctype' {
    . Initialize-ProbeFixture
    $dtd = '<?xml version="1.0"?><!DOCTYPE Task [<!ENTITY e "C:\Missing\entity.exe">]><Task><Actions><Exec><Command>&e;</Command></Exec></Actions></Task>'
    $script:TaskText = @{ 'Dtd' = $dtd }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'Dtd'; FullName = 'C:\Windows\System32\Tasks\Dtd' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText['Dtd'] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert (-not ($text.Contains('entity.exe'))) 'DTD entity was expanded'
    Assert ($text.Contains('# ITEM ERROR tasks unreadable: 1 of 1')) 'Rejected XML not counted as unreadable'
}

Test-Case 'probe-task-xml-only-reads-task-actions' {
    . Initialize-ProbeFixture
    $task = '<Task><Data><Exec><Command>C:\Missing\data.exe</Command></Exec></Data><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\real.bat"</Arguments></Exec></Actions></Task>'
    $truncated = '<Task><Actions><Exec><Command>C:\Missing\half.exe</Command>'
    $script:TaskText = @{ 'Scoped' = $task; 'Broken' = $truncated }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'Scoped'; FullName = 'C:\Windows\System32\Tasks\Scoped' }, [pscustomobject]@{ Name = 'Broken'; FullName = 'C:\Windows\System32\Tasks\Broken' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText[(Split-Path -Leaf $Path)] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('real.bat')) 'Real action missed'
    Assert (-not ($text.Contains('data.exe'))) 'Exec outside Task/Actions was collected'
    Assert (-not ($text.Contains('half.exe'))) 'Truncated task XML produced an action'
    Assert ($text.Contains('# ITEM ERROR tasks unreadable: 1 of 2')) 'Malformed task XML not reported'
}

Test-Case 'probe-task-relative-path-survives-short-name-root' {
    . Initialize-ProbeFixture
    $task = '<Task><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\sn.bat"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'SN' = $task }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'Task1'; FullName = 'C:\Windows\System32\Tasks\Vendor\Task1' }); Errors = 0; Root = 'C:\WINDOWS\SYSTEM32\TASKS' } }
    function Read-TaskText([string]$Path) { return $script:TaskText['SN'] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('[orphan-task] Vendor\Task1')) 'Relative path lost when the store root is spelled differently'
}

Test-Case 'probe-task-xml-ignores-nested-task-document' {
    . Initialize-ProbeFixture
    $nested = '<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Data><x:Task xmlns:x="urn:vendor"><x:Actions><x:Exec><Command>C:\Missing\nested.exe</Command></x:Exec></x:Actions></x:Task></Data><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\outer.bat"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'Nested' = $nested }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'Nested'; FullName = 'C:\Windows\System32\Tasks\Nested' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText['Nested'] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('outer.bat')) 'Real action missed'
    Assert (-not ($text.Contains('nested.exe'))) 'Nested Task document under Data was collected'
}

Test-Case 'probe-task-relative-path-keeps-subfolder-named-tasks' {
    . Initialize-ProbeFixture
    $task = '<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Actions><Exec><Command>C:\Windows\System32\cmd.exe</Command><Arguments>/c "C:\Users\someone\AppData\Roaming\ec\same.bat"</Arguments></Exec></Actions></Task>'
    $script:TaskText = @{ 'T' = $task }
    function Get-TaskFiles { return @{ Files = @([pscustomobject]@{ Name = 'Task1'; FullName = 'C:\Windows\System32\Tasks\Vendor\Tasks\Task1' }); Errors = 0; Root = 'C:\Windows\System32\Tasks' } }
    function Read-TaskText([string]$Path) { return $script:TaskText['T'] }
    Get-OrphanTaskActions
    $text = $script:Lines -join "`n"
    Assert ($text.Contains('[orphan-task] Vendor\Tasks\Task1')) 'Subfolder named Tasks collapsed the relative path'
}
