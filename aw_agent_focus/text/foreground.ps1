# Read only the foreground document or selected tab of explicitly enabled apps.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class ActiveWindow {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint id);
}
"@
$apps = $env:AW_CAPTURE_APPS.Split('|')
$auto = [System.Windows.Automation.AutomationElement]
$condition = [System.Windows.Automation.PropertyCondition]
$types = [System.Windows.Automation.ControlType]
$doc = $condition::new($auto::ControlTypeProperty, $types::Document)
$tab = [System.Windows.Automation.AndCondition]::new(
    $condition::new($auto::ControlTypeProperty, $types::TabItem),
    $condition::new([System.Windows.Automation.SelectionItemPattern]::IsSelectedProperty, $true))
$scope = [System.Windows.Automation.TreeScope]::Descendants
function Get-ActiveTopic {
    $hwnd = [ActiveWindow]::GetForegroundWindow()
    [uint32]$proc = 0
    [void][ActiveWindow]::GetWindowThreadProcessId($hwnd, [ref]$proc)
    $app = [Diagnostics.Process]::GetProcessById($proc).ProcessName
    if ($app -notin $apps) { return }
    $root = $auto::FromHandle($hwnd)
    foreach ($query in @($doc, $tab)) {
        $names = @($root.FindAll($scope, $query) | ForEach-Object {
            $state = $_.Current
            if (!$state.IsOffscreen -and !$state.IsPassword -and $state.Name -and $state.Name -ne $app) {
                $state.Name
            }
        } | Select-Object -Unique)
        if ($names.Count -gt 1) { return }
        if ($names.Count -eq 1 -and $names[0].Length -le 48 -and $hwnd -eq [ActiveWindow]::GetForegroundWindow()) {
            return @{app=$app; title=$names[0]}
        }
    }
}
while ([Diagnostics.Process]::GetProcessById([int]$env:AW_PARENT_PID)) {
    $point = $null
    try { $point = Get-ActiveTopic } catch {}
    if ($null -eq $point) { [Console]::WriteLine('null') }
    else { [Console]::WriteLine((ConvertTo-Json -InputObject $point -Compress)) }
    Start-Sleep -Seconds 3
}
