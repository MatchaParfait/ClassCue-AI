using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("ClassCue-AI")]
[assembly: AssemblyDescription("ClassCue-AI Launcher")]
[assembly: AssemblyProduct("ClassCue-AI")]

internal static class DesktopEntry
{
    [STAThread]
    private static int Main()
    {
        string project = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            string script = Path.Combine(project, "scripts", "desktop_launcher.vbs");
            if (!File.Exists(script))
                throw new FileNotFoundException("Missing ClassCue-AI startup script.", script);
            using (Process.Start(new ProcessStartInfo(
                Path.Combine(Environment.SystemDirectory, "wscript.exe"), "\"" + script + "\"")
            {
                WorkingDirectory = project,
                UseShellExecute = false,
            })) { }
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "ClassCue-AI", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
