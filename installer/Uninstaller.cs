using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Windows.Forms;
using Microsoft.Win32;

namespace VietDubUninstaller
{
    internal static class Program
    {
        private const string AppName = "VietDub Studio";
        private const string UninstallRegKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\VietDubStudio";

        [STAThread]
        private static int Main(string[] args)
        {
            bool silent = false;
            bool deleteUserData = true;
            foreach (string a in args)
            {
                if (string.Equals(a, "--silent", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(a, "/S", StringComparison.OrdinalIgnoreCase))
                {
                    silent = true;
                }
                else if (string.Equals(a, "--keep-user-data", StringComparison.OrdinalIgnoreCase))
                {
                    deleteUserData = false;
                }
            }

            string installDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');

            if (!silent)
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (var dlg = new UninstallForm(installDir))
                {
                    if (dlg.ShowDialog() != DialogResult.OK)
                    {
                        return 0;
                    }
                    deleteUserData = dlg.DeleteUserData;
                }
            }

            try
            {
                PerformUninstall(installDir, deleteUserData);
                if (!silent)
                {
                    MessageBox.Show(
                        "Đã gỡ cài đặt hoàn toàn VietDub Studio khỏi máy tính của bạn.",
                        AppName + " - Gỡ cài đặt",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information
                    );
                }
                return 0;
            }
            catch (Exception ex)
            {
                if (!silent)
                {
                    MessageBox.Show(
                        "Lỗi khi gỡ cài đặt:\n" + ex.Message,
                        AppName + " - Lỗi",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                }
                return 1;
            }
        }

        private static void KillProcessesInDir(string dir)
        {
            string normDir = Path.GetFullPath(dir).TrimEnd('\\').ToLowerInvariant();
            int myPid = Process.GetCurrentProcess().Id;
            foreach (Process p in Process.GetProcesses())
            {
                if (p.Id == myPid) continue;
                try
                {
                    string exePath = p.MainModule != null ? p.MainModule.FileName : string.Empty;
                    if (!string.IsNullOrEmpty(exePath) &&
                        Path.GetFullPath(exePath).ToLowerInvariant().StartsWith(normDir))
                    {
                        p.Kill();
                        p.WaitForExit(3000);
                    }
                }
                catch
                {
                    // Ignore access denied for unrelated system processes
                }
            }
        }

        private static void DeleteShortcuts()
        {
            string desktopLnk = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "VietDub Studio.lnk"
            );
            if (File.Exists(desktopLnk)) File.Delete(desktopLnk);

            string startMenuDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Programs),
                "VietDub Studio"
            );
            if (Directory.Exists(startMenuDir))
            {
                Directory.Delete(startMenuDir, true);
            }
        }

        private static void DeleteRegistryEntry()
        {
            try
            {
                Registry.CurrentUser.DeleteSubKeyTree(UninstallRegKey, false);
            }
            catch
            {
                // Ignore if already absent
            }
        }

        private static void PerformUninstall(string installDir, bool deleteUserData)
        {
            KillProcessesInDir(installDir);
            DeleteShortcuts();
            DeleteRegistryEntry();

            // Clean directories except Uninstall.exe itself (which self-deletes via detached cmd)
            string[] dirsToDelete = new string[]
            {
                "runtime", ".venv", "core", "ai", "ui", "assets", "bin", "docs", "launcher",
                "third_party", "tests", "__pycache__", ".pytest_cache"
            };
            foreach (string sub in dirsToDelete)
            {
                string full = Path.Combine(installDir, sub);
                if (Directory.Exists(full))
                {
                    try { Directory.Delete(full, true); } catch { }
                }
            }

            if (deleteUserData)
            {
                foreach (string sub in new[] { "workspace", "logs" })
                {
                    string full = Path.Combine(installDir, sub);
                    if (Directory.Exists(full))
                    {
                        try { Directory.Delete(full, true); } catch { }
                    }
                }
                foreach (string f in new[] { ".env", ".env.example" })
                {
                    string full = Path.Combine(installDir, f);
                    if (File.Exists(full))
                    {
                        try { File.Delete(full); } catch { }
                    }
                }
            }

            string[] filesToDelete = new string[]
            {
                "main.py", "VietDubStudio.exe", "run_windows.bat", "build_exe.bat",
                "requirements.txt", "requirements-optional.txt", "pyproject.toml",
                "README.md", ".gitignore"
            };
            foreach (string fname in filesToDelete)
            {
                string full = Path.Combine(installDir, fname);
                if (File.Exists(full))
                {
                    try { File.Delete(full); } catch { }
                }
            }

            // Schedule self-deletion of Uninstall.exe and the install directory if empty/deleteUserData
            string selfExe = Process.GetCurrentProcess().MainModule.FileName;
            string cmdArgs = deleteUserData
                ? string.Format("/c ping 127.0.0.1 -n 3 >nul & del /f /q \"{0}\" & rmdir /s /q \"{1}\"", selfExe, installDir)
                : string.Format("/c ping 127.0.0.1 -n 3 >nul & del /f /q \"{0}\"", selfExe);

            Process.Start(new ProcessStartInfo
            {
                FileName = "cmd.exe",
                Arguments = cmdArgs,
                WindowStyle = ProcessWindowStyle.Hidden,
                CreateNoWindow = true,
                UseShellExecute = false
            });
        }
    }

    internal sealed class UninstallForm : Form
    {
        private readonly CheckBox _chkUserData;
        public bool DeleteUserData { get { return _chkUserData.Checked; } }

        public UninstallForm(string installDir)
        {
            Text = "Gỡ cài đặt VietDub Studio";
            Width = 460;
            Height = 250;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(20, 21, 27);
            ForeColor = Color.FromArgb(232, 234, 240);

            var lblTitle = new Label
            {
                Text = "Gỡ cài đặt VietDub Studio",
                Font = new Font("Segoe UI", 12f, FontStyle.Bold),
                ForeColor = Color.FromArgb(34, 211, 238),
                Location = new Point(20, 18),
                AutoSize = true
            };

            var lblDesc = new Label
            {
                Text = "Thao tác này sẽ xóa ứng dụng, .venv, shortcut Desktop/Start Menu\nvà mục đăng ký khỏi:\n" + installDir,
                Font = new Font("Segoe UI", 9.5f),
                Location = new Point(20, 50),
                Size = new Size(410, 56)
            };

            _chkUserData = new CheckBox
            {
                Text = "Xóa luôn cache tạm, logs và cấu hình (.env, workspace)",
                Checked = true,
                Font = new Font("Segoe UI", 9.5f),
                Location = new Point(20, 118),
                AutoSize = true
            };

            var btnUninstall = new Button
            {
                Text = "Gỡ cài đặt",
                DialogResult = DialogResult.OK,
                BackColor = Color.FromArgb(220, 53, 69),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Size = new Size(115, 34),
                Location = new Point(200, 162)
            };
            btnUninstall.FlatAppearance.BorderSize = 0;

            var btnCancel = new Button
            {
                Text = "Hủy",
                DialogResult = DialogResult.Cancel,
                BackColor = Color.FromArgb(36, 39, 51),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Size = new Size(95, 34),
                Location = new Point(328, 162)
            };
            btnCancel.FlatAppearance.BorderSize = 0;

            Controls.AddRange(new Control[] { lblTitle, lblDesc, _chkUserData, btnUninstall, btnCancel });
            AcceptButton = btnUninstall;
            CancelButton = btnCancel;
        }
    }
}
