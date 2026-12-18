# 只操作当前测试进程和临时 WebView 配置，不登录或发布。
param([string]$Binary = 'src-tauri\target\release\video-publisher.exe', [switch]$CheckCommentSave)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$env:WEBVIEW2_USER_DATA_FOLDER = Join-Path $PWD ('output\playwright\view-' + [guid]::NewGuid())
$dir = New-Item -ItemType Directory -Path $env:WEBVIEW2_USER_DATA_FOLDER
$sample = Join-Path $dir '合成素材.mp4'
ffmpeg -loglevel error -f lavfi -i testsrc2=size=640x360:duration=3 -pix_fmt yuv420p $sample
if ($LASTEXITCODE) {throw '测试视频生成失败'}
$all = [System.Windows.Automation.Condition]::TrueCondition
$desc = [System.Windows.Automation.TreeScope]::Descendants
function Find-PublisherControl($start,$name,$type='*') {
    for ($attempt=0;$attempt -lt 20;$attempt++) {
        $control = $start.FindAll($desc,$all) | Where-Object {
            $_.Current.Name -like $name -and $_.Current.ControlType.ProgrammaticName -like "ControlType.$type"
        } | Select-Object -First 1
        if($control) { return $control }
        Start-Sleep -Milliseconds 350
    }
    throw "未找到控件 $name"
}
function Invoke-PublisherButton($start,$label) {
    $item = Find-PublisherControl $start $label Button
    $item.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Start-Sleep -Milliseconds 400
}
$app = Start-Process -FilePath (Resolve-Path -LiteralPath $Binary).Path -WindowStyle Hidden -PassThru
try {
    Start-Sleep 3
    $app.Refresh()
    if($app.HasExited -or !$app.MainWindowHandle) {throw '请先退出其他映发实例'}
    $root=[System.Windows.Automation.AutomationElement]::FromHandle($app.MainWindowHandle)
    $null=Find-PublisherControl $root '后台服务运行中'
    Invoke-PublisherButton $root '评论助手'
    $null=Find-PublisherControl $root '新建回复规则'
    $null=Find-PublisherControl $root '保存规则' Button
    Invoke-PublisherButton $root '添加一组关键词和回复'
    $null=Find-PublisherControl $root '移除第2组' Button
    if ($CheckCommentSave) {
        if ($Binary -notlike '*v03smoke*') {throw '保存测试只在隔离构建中执行'}
        Invoke-PublisherButton $root '移除第2组'
        $inputs=@($root.FindAll($desc,$all) | Where-Object {$_.Current.ControlType.ProgrammaticName -eq 'ControlType.Edit'})
        if($inputs.Count -ne 4){throw "评论表单字段数量异常 $($inputs.Count)"}
        $values=@([DateTime]::UtcNow.Ticks.ToString(),'教程，步骤','详见置顶说明','求教程')
        for($n=0;$n -lt 4;$n++){
            $inputs[$n].GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($values[$n])
        }
        $null=Find-PublisherControl $root '详见置顶说明' Text
        Invoke-PublisherButton $root '保存规则'
        $null=Find-PublisherControl $root $values[0]
        $null=Find-PublisherControl $root '已保存，尚未开启'
        $null=Find-PublisherControl $root '试填不发送' Button
        Invoke-PublisherButton $root '试填不发送'
        $null=Find-PublisherControl $root '*请先在账号管理中登录对应平台*'
        $null=Find-PublisherControl $root '已保存，尚未开启'
        Write-Output '断网试填按钮与未登录拦截通过'
        Write-Output '桌面模拟匹配、保存规则、默认未开启通过'
    }
    Invoke-PublisherButton $root '返回编辑'
    Write-Output '评论助手入口、多组规则编辑通过'
    foreach ($name in '微信视频号','快手','百家号','TikTok','YouTube') {
        $box=Find-PublisherControl $root $name CheckBox
        $toggle=$box.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
        if ($toggle.Current.ToggleState -ne 'Off') {throw "不应默认授权 $name"}
        $toggle.Toggle()
    }
    $null=Find-PublisherControl $root '*已选 8 个平台*'
    Invoke-PublisherButton $root '拖放视频*'
    $dialog=Find-PublisherControl $root '*' Window
    Start-Sleep 1
    if ($dialog.Current.ClassName -ne '#32770') {throw '不是原生文件对话框'}
    if (-not ('PublisherDialog' -as [type])) {
        Add-Type -TypeDefinition "
using System;
using System.Runtime.InteropServices;
public static class PublisherDialog {
 [DllImport(""user32.dll"")] public static extern IntPtr GetDlgItem(IntPtr window, int id);
 [DllImport(""user32.dll"", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, string value);
 [DllImport(""user32.dll"")] public static extern bool PostMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
}"
    }
    $handle=[IntPtr]$dialog.Current.NativeWindowHandle
    $fileNameBox=[PublisherDialog]::GetDlgItem($handle,1148)
    $open=[PublisherDialog]::GetDlgItem($handle,1)
    if (!$fileNameBox -or !$open) {throw '未找到文件输入或打开按钮'}
    $null=[PublisherDialog]::SendMessage($fileNameBox,12,[IntPtr]::Zero,$sample)
    $null=[PublisherDialog]::PostMessage($open,245,[IntPtr]::Zero,[IntPtr]::Zero)
    $null=Find-PublisherControl $root '*点击更换图片*'
    Invoke-PublisherButton $root '查看预览'
    $null=Find-PublisherControl $root '各平台封面预览'
    $null=Find-PublisherControl $root 'YouTube封面'
    $null=Find-PublisherControl $root '微信视频号封面'
    Invoke-PublisherButton $root '关闭'
    Invoke-PublisherButton $root '保存草稿'
    Invoke-PublisherButton $root '草稿箱*'
    $null=Find-PublisherControl $root '载入'
    Invoke-PublisherButton $root '账号管理'
    $null=Find-PublisherControl $root '扫码登录'
    $null=Find-PublisherControl $root '登录账号'
    Write-Output '桌面后台、八个平台开关、中文文件导入、截帧、封面预览、草稿及账号页通过'
} finally {
    if (!$app.HasExited) {Stop-Process -InputObject $app}
    Remove-Item Env:WEBVIEW2_USER_DATA_FOLDER
}
