# Pure fixtures; the worker's registry seam (Open-ShellStore) is replaced, so no real hive is read.
# The worker owns section 07 because the registry provider costs up to ~1.8 s per miss and
# multiplies that across every CLSID reference (2026-12-03: section 07 needed ~7 minutes).
function Initialize-ShellFixture {
    $tokens=$null; $errors=$null
    $ast=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path $source 'scripts/bounded-worker.ps1'),[ref]$tokens,[ref]$errors)
    Assert (@($errors).Count -eq 0) ('bounded-worker.ps1 does not parse: ' + ($errors -join '; '))
    foreach($name in @('Get-ShellValue','Get-ShellServerValue','Add-ShellLine','Resolve-ShellClsid','Add-ShellRef','Get-ShellPersistence')){
        $node=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
        Assert ($null -ne $node) ('missing worker function ' + $name)
        . ([scriptblock]::Create($node.Extent.Text))
    }
    $script:ShellNodes=@{}
    $script:Records=New-Object 'System.Collections.Generic.List[object]'
    $script:Limits=New-Object 'System.Collections.Generic.List[string]'
    $script:Errors=New-Object 'System.Collections.Generic.List[string]'
    $script:ShellClockCalls=0
    $script:ShellClockStop=9999
    $job=[pscustomobject]@{maxEntries=1000;seconds=60;pattern='(?!)'}
    Remove-Variable -Name ShellSeen -Scope Script -ErrorAction Ignore
    $script:ShellStats=@{entries=0}
    $records=$script:Records; $limits=$script:Limits; $errors=$script:Errors; $stats=$script:ShellStats
    function Limit([string]$Reason){ if($script:Limits -notcontains $Reason){ $script:Limits.Add($Reason) } }
    function Check-Time {
        $script:ShellClockCalls++
        if($script:ShellClockCalls -ge $script:ShellClockStop){ Limit 'time-limit'; return $false }
        return $true
    }
    function Save-Probe([bool]$Complete){ }
    function Add-ShellNode([string]$Hive,[string]$View,[string]$Path,[string]$Default='',[string[]]$Children=@()){
        $script:ShellNodes[($Hive+'/'+$View+'/'+$Path)]=[pscustomobject]@{Default=$Default;Children=@($Children)}
    }
    function Open-ShellStore([string]$Hive,[string]$View,[string]$Path){
        $key=$Hive+'/'+$View+'/'+$Path
        if(-not $script:ShellNodes.ContainsKey($key)){ return $null }
        $node=$script:ShellNodes[$key]
        $fake=[pscustomobject]@{Default=$node.Default;Children=$node.Children}
        $fake | Add-Member ScriptMethod GetSubKeyNames { return @($this.Children) }
        $fake | Add-Member ScriptMethod GetValue { param($name,$default,$options) if($name -eq ''){return $this.Default};return $default }
        $fake | Add-Member ScriptMethod Close { }
        return $fake
    }
    function Get-ShellText { return (($script:Records | ForEach-Object { $_.text }) -join "`n") }
}
Test-Case 'named-shell-handler-default-clsid-and-user-override-retained' {
    . Initialize-ShellFixture
    $job.pattern='SuspiciousVendor'
    $clsid='{00000000-0000-0000-0000-000000000001}'
    Add-ShellNode -Hive user -View 64 -Path 'SOFTWARE\Classes\*\shellex' -Children @('ContextMenuHandlers')
    Add-ShellNode -Hive user -View 64 -Path 'SOFTWARE\Classes\*\shellex\ContextMenuHandlers' -Children @('ProductName')
    Add-ShellNode -Hive user -View 64 -Path 'SOFTWARE\Classes\*\shellex\ContextMenuHandlers\ProductName' -Default $clsid
    Add-ShellNode -Hive machine -View 64 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\Benign\shell.dll'
    Add-ShellNode -Hive user -View 64 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\SuspiciousVendor\override.dll'
    Get-ShellPersistence
    $text=Get-ShellText
    Assert ($text.Contains('ProductName') -and $text.Contains('override.dll') -and $text.Contains('shell.dll')) 'Named/default CLSID or user override lost'
    Assert ($text.Contains('[user/64]') -and $text.Contains('[machine/64]')) 'Registry scope was collapsed'
    Assert ($text.Contains('<<< CANDIDATE')) 'Candidate marker missing'
}
Test-Case '32-bit-bho-resolves-only-its-own-view' {
    . Initialize-ShellFixture
    $clsid='{00000000-0000-0000-0000-000000000002}'
    $bho='SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Browser Helper Objects'
    Add-ShellNode -Hive machine -View 32 -Path $bho -Children @($clsid)
    Add-ShellNode -Hive machine -View 64 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\Wrong64\server.dll'
    Add-ShellNode -Hive machine -View 32 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\Machine32\server.dll'
    Add-ShellNode -Hive user -View 32 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\User32\server.dll'
    Get-ShellPersistence
    $text=Get-ShellText
    Assert ($text.Contains('Machine32') -and $text.Contains('User32') -and -not $text.Contains('Wrong64')) '32-bit BHO resolved the wrong registry view'
    Assert (-not $text.Contains('WOW6432Node')) 'Registry view was emulated with a WOW6432Node path'
    Assert ($text.Contains('[machine/32]') -and $text.Contains('[user/32]')) '32-bit view token missing'
}
Test-Case 'direct-icon-handler-collected-without-family-pattern' {
    . Initialize-ShellFixture
    $clsid='{00000000-0000-0000-0000-000000000003}'
    Add-ShellNode -Hive user -View 64 -Path 'SOFTWARE\Classes\Directory\shellex' -Children @('IconHandler')
    Add-ShellNode -Hive user -View 64 -Path 'SOFTWARE\Classes\Directory\shellex\IconHandler' -Default $clsid
    Add-ShellNode -Hive user -View 64 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\UnknownProduct\icon.dll'
    Get-ShellPersistence
    Assert ((Get-ShellText).Contains('icon.dll')) 'Initial discovery suppressed an unknown family'
}
Test-Case 'shell-verb-command-line-is-evidence' {
    . Initialize-ShellFixture
    $job.pattern='FixtureVendor'
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shell' -Children @('FixtureAction')
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shell\FixtureAction\command' -Default '"C:\FixtureVendor\act.exe" "%1"'
    Get-ShellPersistence
    $text=Get-ShellText
    Assert ($text.Contains('FixtureAction\command = "C:\FixtureVendor\act.exe" "%1"')) 'Shell verb command line not retained verbatim'
    Assert ($text.Contains('<<< CANDIDATE')) 'Candidate marker missing on shell verb'
}
Test-Case 'unresolved-clsid-is-marked-not-dropped' {
    . Initialize-ShellFixture
    $clsid='{00000000-0000-0000-0000-000000000004}'
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\Drive\shellex' -Children @('OverlayHandler')
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\Drive\shellex\OverlayHandler' -Default $clsid
    Get-ShellPersistence
    Assert ((Get-ShellText).Contains('UNRESOLVED (requires review)')) 'Unresolvable handler was silently dropped'
}
Test-Case 'entry-cap-stops-and-marks-partial' {
    . Initialize-ShellFixture
    $job.maxEntries=1
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shell' -Children @('First','Second','Third')
    foreach($verb in 'First','Second','Third'){
        Add-ShellNode -Hive machine -View 64 -Path ("SOFTWARE\Classes\*\shell\$verb\command") -Default ('"C:\V\'+$verb+'.exe"')
    }
    Get-ShellPersistence
    Assert ($script:Records.Count -eq 1) ('entry cap ignored: ' + $script:Records.Count)
    Assert ('entry-limit' -in $script:Limits) 'Entry cap not recorded as a limit'
}
Test-Case 'time-budget-stops-without-throwing' {
    . Initialize-ShellFixture
    $script:ShellClockStop=2
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shell' -Children @('First','Second')
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shell\First\command' -Default '"C:\V\First.exe"'
    Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shell\Second\command' -Default '"C:\V\Second.exe"'
    Get-ShellPersistence
    Assert ('time-limit' -in $script:Limits) 'Time budget not recorded as a limit'
    Assert ($script:Records.Count -le 2) 'Time budget did not stop the enumeration'
}
Test-Case 'unreadable-category-is-recorded-as-item-error' {
    . Initialize-ShellFixture
    $broken=[pscustomobject]@{Default='';Children=@()}
    $broken | Add-Member ScriptMethod GetSubKeyNames { throw 'Simulated access denied' }
    $broken | Add-Member ScriptMethod GetValue { param($name,$default,$options) return '' }
    $broken | Add-Member ScriptMethod Close { }
    function Open-ShellStore([string]$Hive,[string]$View,[string]$Path){
        if($Path -eq 'SOFTWARE\Classes\*\shellex'){ return $broken }
        return $null
    }
    Get-ShellPersistence
    Assert (($script:Errors -join '; ').Contains('shell categories unreadable')) 'Unreadable category swallowed'
}

Test-Case 'shared-registration-reached-from-both-views-is-one-row' {
    . Initialize-ShellFixture
    # The same *\shellex mount is visible in the 64-bit and 32-bit view of a shared branch.
    $clsid='{00000000-0000-0000-0000-000000000005}'
    foreach($view in '64','32'){
        Add-ShellNode -Hive machine -View $view -Path 'SOFTWARE\Classes\*\shellex' -Children @('SharedHandler')
        Add-ShellNode -Hive machine -View $view -Path 'SOFTWARE\Classes\*\shellex\SharedHandler' -Default $clsid
    }
    Add-ShellNode -Hive machine -View 64 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\Shared\handler.dll'
    Get-ShellPersistence
    $lines=@($script:Records | ForEach-Object { $_.text })
    Assert ($lines.Count -eq 1) ('shared registration duplicated: ' + $lines.Count + ' rows')
    Assert ($lines[0] -like 'SHELEX*' -and $lines[0] -like '*[machine/64]*') 'Resolved row lost its server view'
}
Test-Case 'same-mount-with-two-real-servers-keeps-both-views' {
    . Initialize-ShellFixture
    $clsid='{00000000-0000-0000-0000-000000000009}'
    foreach($view in '64','32'){
        Add-ShellNode -Hive machine -View $view -Path 'SOFTWARE\Classes\*\shellex' -Children @('DualView')
        Add-ShellNode -Hive machine -View $view -Path 'SOFTWARE\Classes\*\shellex\DualView' -Default $clsid
    }
    Add-ShellNode -Hive machine -View 64 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\Dual\server64.dll'
    Add-ShellNode -Hive machine -View 32 -Path "SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -Default 'C:\Dual\server32.dll'
    Get-ShellPersistence
    $text=Get-ShellText
    Assert ($text.Contains('server64.dll') -and $text.Contains('server32.dll')) 'Distinct 32/64-bit servers were collapsed'
    Assert ($text.Contains('[machine/64]') -and $text.Contains('[machine/32]')) 'View tokens collapsed'
}
Test-Case 'category-guid-key-name-outranks-its-default-value' {
    . Initialize-ShellFixture
    $keyClsid='{00000000-0000-0000-0000-000000000006}'
    $defaultClsid='{00000000-0000-0000-0000-000000000007}'
    Add-ShellNode -Hive user -View 64 -Path 'SOFTWARE\Classes\*\shellex' -Children @($keyClsid)
    Add-ShellNode -Hive user -View 64 -Path "SOFTWARE\Classes\*\shellex\$keyClsid" -Default $defaultClsid
    Add-ShellNode -Hive user -View 64 -Path "SOFTWARE\Classes\CLSID\$keyClsid\InprocServer32" -Default 'C:\FromKeyName\handler.dll'
    Add-ShellNode -Hive user -View 64 -Path "SOFTWARE\Classes\CLSID\$defaultClsid\InprocServer32" -Default 'C:\FromDefault\handler.dll'
    Get-ShellPersistence
    $text=Get-ShellText
    Assert ($text.Contains('FromKeyName')) 'GUID key name ignored'
    Assert (-not $text.Contains('FromDefault')) 'Default value overrode the GUID key name'
}
Test-Case 'unresolved-bho-keeps-its-source-view' {
    . Initialize-ShellFixture
    $clsid='{00000000-0000-0000-0000-000000000008}'
    $bho='SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Browser Helper Objects'
    Add-ShellNode -Hive machine -View 32 -Path $bho -Children @($clsid)
    Get-ShellPersistence
    $text=Get-ShellText
    Assert ($text.Contains('UNRESOLVED')) 'Unresolvable BHO dropped'
    Assert ($text.Contains('view=32')) 'Source view lost on an unresolved BHO'
}
Test-Case 'complete-collection-returns-one-integer-exit-code' {
    $tokens=$null;$errors=$null
    $ast=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path $source 'scripts/collect-forensics.ps1'),[ref]$tokens,[ref]$errors)
    $node=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Complete-Collection'},$true)
    Assert ($null -ne $node) 'Complete-Collection not found'
    . ([scriptblock]::Create($node.Extent.Text))
    $OutDir=Join-Path $run 'done-contract';[void](New-Item -ItemType Directory $OutDir)
    $sections=New-Object 'System.Collections.Generic.List[object]'
    $sections.Add([pscustomobject]@{status='PARTIAL'})
    $script:StartedAt='2026-12-03T00:00:00+08:00'; $script:ResumeActive=$false
    $script:StateCalls=New-Object 'System.Collections.Generic.List[bool]'
    function Write-CollectionState([bool]$Complete){ $script:StateCalls.Add($Complete); return 0 }
    function Write-TextAtomic([string]$Path,[string]$Text){ [IO.File]::WriteAllText($Path,$Text); return $true }
    $code=Complete-Collection
    Assert ($code -is [int]) ('exit code is not a single integer: ' + (@($code) -join ','))
    Assert (@($code).Count -eq 1) 'exit code collection leaked extra values'
    Assert ($code -eq 0) 'successful completion did not return 0'
    function Write-TextAtomic([string]$Path,[string]$Text){ return $false }
    $failed=Complete-Collection
    Assert ($failed -eq 1) 'DONE write failure did not return 1'
    Assert ($script:StateCalls.Contains($false)) 'DONE write failure left the status claiming complete'
}
Test-Case 'duplicate-detection-is-exact-not-case-insensitive' {
    . Initialize-ShellFixture
    Add-ShellLine 'SHELLCMD HKLM:\SOFTWARE\Classes\*\shell\V\command = "C:\V\App.EXE"'
    Add-ShellLine 'SHELLCMD HKLM:\SOFTWARE\Classes\*\shell\V\command = "C:\V\app.exe"'
    Add-ShellLine 'SHELLCMD HKLM:\SOFTWARE\Classes\*\shell\V\command = "C:\V\App.EXE"'
    Assert ($script:Records.Count -eq 2) ('case-only difference collapsed: ' + $script:Records.Count + ' rows')
}
Test-Case 'budget-cut-anywhere-in-resolution-never-reports-unresolved' {
    # The clock is stopped at every possible call index; whenever the budget is reported as
    # exhausted, no row may claim the handler is unresolved. This also covers a cut on the
    # last registry read, which a single post-loop check would miss.
    $cutSeen=$false
    foreach($stop in 2..20){
        . Initialize-ShellFixture
        $clsid='{00000000-0000-0000-0000-00000000000A}'
        Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shellex' -Children @('CutHandler')
        Add-ShellNode -Hive machine -View 64 -Path 'SOFTWARE\Classes\*\shellex\CutHandler' -Default $clsid
        # No CLSID registration at all: without a budget cut this row becomes UNRESOLVED.
        $script:ShellClockStop=$stop
        Get-ShellPersistence
        if('time-limit' -in $script:Limits){
            $cutSeen=$true
            Assert (-not (Get-ShellText).Contains('UNRESOLVED')) ('stop=' + $stop + ': a budget cut was reported as an unresolved handler')
        }
    }
    Assert $cutSeen 'No call index in 2..20 exhausted the budget; the invariant was never exercised'
    # The highest index is past the last registry read, so it only trips the closing check.
    Assert ('time-limit' -in $script:Limits) 'The call index after the last read did not record a budget cut'
}
