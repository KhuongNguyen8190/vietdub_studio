using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

namespace VietDubStudioLauncher
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            string runtimePythonw = Path.Combine(baseDir, "runtime", "pythonw.exe");
            string venvPythonw = Path.Combine(baseDir, ".venv", "Scripts", "pythonw.exe");
            string pythonwPath = File.Exists(runtimePythonw) ? runtimePythonw : venvPythonw;
            string mainPyPath = Path.Combine(baseDir, "main.py");
            string envExamplePath = Path.Combine(baseDir, ".env.example");
            string envPath = Path.Combine(baseDir, ".env");
            string logsDir = Path.Combine(baseDir, "logs");
            string stderrLogPath = Path.Combine(logsDir, "launcher_stderr.log");

            if (!File.Exists(pythonwPath))
            {
                MessageBox.Show(
                    "Khong tim thay moi truong Python tai:\n" + runtimePythonw + "\nhoac\n" + venvPythonw +
                    "\n\nVui long cai dat lai bang VietDubStudio_Setup.exe.",
                    "VietDub Studio - Thieu moi truong",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            if (!File.Exists(mainPyPath))
            {
                MessageBox.Show(
                    "Khong tim thay file main.py tai:\n" + mainPyPath,
                    "VietDub Studio - Loi khoi dong",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            if (!File.Exists(envPath) && File.Exists(envExamplePath))
            {
                try
                {
                    File.Copy(envExamplePath, envPath, false);
                }
                catch
                {
                    // Non-fatal; app will still launch and prompt for key in UI
                }
            }

            Directory.CreateDirectory(logsDir);

            var argBuilder = new StringBuilder();
            argBuilder.Append('"').Append(mainPyPath).Append('"');
            bool isCheckMode = false;
            foreach (string a in args)
            {
                if (string.Equals(a, "--check", StringComparison.OrdinalIgnoreCase))
                {
                    isCheckMode = true;
                }
                argBuilder.Append(' ').Append('"').Append(a.Replace("\"", "\\\"")).Append('"');
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonwPath,
                Arguments = argBuilder.ToString(),
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = isCheckMode,
                StandardErrorEncoding = isCheckMode ? Encoding.UTF8 : null
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";

            try
            {
                using (Process proc = Process.Start(psi))
                {
                    if (proc == null)
                    {
                        MessageBox.Show(
                            "Khong the khoi chay tien trinh pythonw.exe.",
                            "VietDub Studio - Loi",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error
                        );
                        return 1;
                    }

                    string stderrOutput = string.Empty;
                    if (isCheckMode)
                    {
                        proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                        {
                            if (e.Data != null)
                            {
                                stderrOutput += e.Data + Environment.NewLine;
                            }
                        };
                        proc.BeginErrorReadLine();
                    }

                    int waitMs = isCheckMode ? 30000 : 1500;
                    bool exited = proc.WaitForExit(waitMs);
                    if (exited)
                    {
                        proc.WaitForExit();
                        if (isCheckMode && !string.IsNullOrWhiteSpace(stderrOutput))
                        {
                            File.WriteAllText(stderrLogPath, stderrOutput, Encoding.UTF8);
                        }
                        if (proc.ExitCode != 0)
                        {
                            string logHint = File.Exists(Path.Combine(logsDir, "app.log"))
                                ? Path.Combine(logsDir, "app.log")
                                : stderrLogPath;
                            MessageBox.Show(
                                "VietDub Studio gap loi khi khoi dong (ma loi " + proc.ExitCode + ").\n" +
                                "Xem chi tiet tai: " + logHint,
                                "VietDub Studio - Loi khoi dong",
                                MessageBoxButtons.OK,
                                MessageBoxIcon.Error
                            );
                        }
                        return proc.ExitCode;
                    }

                    // App is alive and running smoothly; launcher can exit immediately.
                    return 0;
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "Loi khi khoi dong VietDub Studio:\n" + ex.Message,
                    "VietDub Studio - Loi",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }
        }
    }
}
