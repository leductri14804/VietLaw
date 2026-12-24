param([string]$IconPath)

Add-Type @'
using System;
using System.Runtime.InteropServices;

public static class VietLawTaskbarIdentity
{
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string appID);

    public static void Apply()
    {
        int result = SetCurrentProcessExplicitAppUserModelID("com.vietlaw");
        if (result != 0)
        {
            Marshal.ThrowExceptionForHR(result);
        }
    }
}
'@

# PowerShell hosts this WPF window, so Windows otherwise groups it under the
# terminal icon. Set VietLaw's identity before creating any UI.
[VietLawTaskbarIdentity]::Apply()

Add-Type -AssemblyName PresentationFramework

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="VietLaw" Width="420" Height="178" WindowStartupLocation="CenterScreen"
        WindowStyle="None" ResizeMode="NoResize" AllowsTransparency="True"
        Background="Transparent" Topmost="True" ShowInTaskbar="True">
  <Border Background="#18181B" BorderBrush="#3F3F46" BorderThickness="1" CornerRadius="16" Padding="24">
    <Grid>
      <Grid.RowDefinitions>
        <RowDefinition Height="Auto"/><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/>
      </Grid.RowDefinitions>
      <Button x:Name="MinimizeButton" Grid.Row="0" Width="30" Height="30" HorizontalAlignment="Right" VerticalAlignment="Top"
              Margin="0,-12,-12,0" Background="Transparent" BorderThickness="0" Foreground="#A1A1AA"
              FontFamily="Segoe UI Semibold" FontSize="20" Content="&#x2212;" ToolTip="Thu nh&#x1ECF;" Cursor="Hand"/>
      <StackPanel Grid.Row="0" Orientation="Horizontal">
        <Border Width="40" Height="40" CornerRadius="10" Background="#D97706">
          <Viewbox Margin="8">
            <Canvas Width="24" Height="24">
              <Line X1="12" Y1="4" X2="12" Y2="20" Stroke="#18181B" StrokeThickness="2"/>
              <Line X1="6" Y1="8" X2="18" Y2="8" Stroke="#18181B" StrokeThickness="2"/>
              <Line X1="7" Y1="20" X2="17" Y2="20" Stroke="#18181B" StrokeThickness="2"/>
              <Ellipse Canvas.Left="2" Canvas.Top="12" Width="8" Height="4" Fill="#18181B"/>
              <Ellipse Canvas.Left="14" Canvas.Top="12" Width="8" Height="4" Fill="#18181B"/>
            </Canvas>
          </Viewbox>
        </Border>
        <StackPanel Margin="14,0,0,0" VerticalAlignment="Center">
          <TextBlock Text="VietLaw" Foreground="#FAFAFA" FontFamily="Segoe UI Semibold" FontSize="20"/>
          <TextBlock Text="&#x110;ang kh&#x1EDF;i &#x111;&#x1ED9;ng &#x1EE9;ng d&#x1EE5;ng&#x2026;" Foreground="#A1A1AA" FontFamily="Segoe UI" FontSize="13" Margin="0,4,0,0"/>
        </StackPanel>
      </StackPanel>
      <ProgressBar Grid.Row="1" Height="4" Margin="0,24,0,0" IsIndeterminate="True" Foreground="#F59E0B" Background="#27272A" BorderThickness="0"/>
      <TextBlock Grid.Row="2" Text="&#x110;ang chu&#x1EA9;n b&#x1ECB; c&#x1A1; s&#x1EDF; d&#x1EEF; li&#x1EC7;u v&#xE0; m&#xE1;y ch&#x1EE7;" Foreground="#71717A" FontFamily="Segoe UI" FontSize="11" Margin="0,12,0,0"/>
    </Grid>
  </Border>
</Window>
'@

$reader = New-Object System.Xml.XmlNodeReader $xaml
$window = [Windows.Markup.XamlReader]::Load($reader)
if ($IconPath -and (Test-Path -LiteralPath $IconPath)) {
    $window.Icon = [System.Windows.Media.Imaging.BitmapFrame]::Create([uri]$IconPath)
}
$minimizeButton = $window.FindName('MinimizeButton')
# Route through WPF's native system command, just like a normal title-bar
# minimize button. This remains immediate and lets Windows own the animation.
$minimizeButton.Add_Click({ [System.Windows.SystemCommands]::MinimizeWindow($window) })

# A launcher crash must not strand an always-on-top indicator forever.
$expiry = New-Object System.Windows.Threading.DispatcherTimer
$expiry.Interval = [TimeSpan]::FromMinutes(3)
$expiry.Add_Tick({
    $expiry.Stop()
    $window.Close()
})
$expiry.Start()
$null = $window.ShowDialog()
