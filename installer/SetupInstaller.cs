using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

namespace VietDubSetup
{
    internal static class Program
    {
        public const string AppName = "VietDub Studio";
        public const string AppVersion = "1.0.0";
        public const string UninstallRegKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\VietDubStudio";

        [STAThread]
        private static int Main(string[] args)
        {
            bool silent = false;
            bool createShortcuts = true;
            string customDir = null;

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (string.Equals(a, "--silent", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(a, "/S", StringComparison.OrdinalIgnoreCase))
                {
                    silent = true;
                }
                else if (string.Equals(a, "--no-shortcuts", StringComparison.OrdinalIgnoreCase))
                {
                    createShortcuts = false;
                }
                else if (string.Equals(a, "--install-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    customDir = args[++i];
                }
            }

            string defaultDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs",
                "VietDubStudio"
            );
            string targetDir = string.IsNullOrWhiteSpace(customDir) ? defaultDir : Path.GetFullPath(customDir);

            if (silent)
            {
                try
                {
                    InstallEngine.RunInstall(targetDir, createShortcuts, (pct, msg) => { });
                    return 0;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine(ex.ToString());
                    return 1;
                }
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new SetupForm(targetDir));
            return 0;
        }
    }

    internal static class InstallEngine
    {
        private const string TrailerMagic = "VDSP";

        private static string ExtractEmbeddedPayloadZip()
        {
            string exePath = Process.GetCurrentProcess().MainModule.FileName;
            string tempZip = Path.Combine(Path.GetTempPath(), "vietdub_payload_" + Guid.NewGuid().ToString("N") + ".zip");

            using (var fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                if (fs.Length < 12)
                {
                    throw new InvalidOperationException("File cài đặt bị hỏng (thiếu dữ liệu đính kèm).");
                }
                fs.Seek(-12, SeekOrigin.End);
                using (var br = new BinaryReader(fs, Encoding.ASCII, true))
                {
                    long payloadOffset = br.ReadInt64();
                    byte[] magic = br.ReadBytes(4);
                    string magicStr = Encoding.ASCII.GetString(magic);
                    if (magicStr != TrailerMagic || payloadOffset <= 0 || payloadOffset >= fs.Length - 12)
                    {
                        throw new InvalidOperationException("Không tìm thấy gói dữ liệu cài đặt nhúng (VDSP).");
                    }

                    long payloadLen = (fs.Length - 12) - payloadOffset;
                    fs.Seek(payloadOffset, SeekOrigin.Begin);
                    using (var outFs = File.Create(tempZip))
                    {
                        byte[] buf = new byte[1024 * 1024];
                        long remaining = payloadLen;
                        while (remaining > 0)
                        {
                            int toRead = (int)Math.Min(buf.Length, remaining);
                            int read = fs.Read(buf, 0, toRead);
                            if (read <= 0) break;
                            outFs.Write(buf, 0, read);
                            remaining -= read;
                        }
                    }
                }
            }
            return tempZip;
        }

        public static void RunInstall(
            string installDir,
            bool createShortcuts,
            Action<int, string> reportProgress)
        {
            reportProgress(2, "Đang chuẩn bị thư mục cài đặt...");
            Directory.CreateDirectory(installDir);

            string tempZip = null;
            try
            {
                reportProgress(5, "Đang giải nén gói ứng dụng & Python AI độc lập...");
                tempZip = ExtractEmbeddedPayloadZip();

                string normRoot = Path.GetFullPath(installDir);
                using (ZipArchive archive = ZipFile.OpenRead(tempZip))
                {
                    int total = Math.Max(1, archive.Entries.Count);
                    int done = 0;
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string destPath = Path.GetFullPath(Path.Combine(normRoot, entry.FullName));
                        if (!destPath.StartsWith(normRoot, StringComparison.OrdinalIgnoreCase))
                        {
                            continue;
                        }
                        if (string.IsNullOrEmpty(entry.Name))
                        {
                            Directory.CreateDirectory(destPath);
                        }
                        else
                        {
                            Directory.CreateDirectory(Path.GetDirectoryName(destPath));
                            entry.ExtractToFile(destPath, true);
                        }
                        done++;
                        if (done % 150 == 0 || done == total)
                        {
                            int pct = 10 + (int)(80.0 * done / total);
                            reportProgress(pct, string.Format("Đang cài đặt tệp tin ({0}/{1})...", done, total));
                        }
                    }
                }
            }
            finally
            {
                if (!string.IsNullOrEmpty(tempZip) && File.Exists(tempZip))
                {
                    try { File.Delete(tempZip); } catch { }
                }
            }

            string envFile = Path.Combine(installDir, ".env");
            string envExample = Path.Combine(installDir, ".env.example");
            if (!File.Exists(envFile) && File.Exists(envExample))
            {
                File.Copy(envExample, envFile, false);
            }

            Directory.CreateDirectory(Path.Combine(installDir, "logs"));
            Directory.CreateDirectory(Path.Combine(installDir, "workspace", "cache"));
            Directory.CreateDirectory(Path.Combine(installDir, "workspace", "exports"));

            if (createShortcuts)
            {
                reportProgress(94, "Đang tạo lối tắt Desktop & Start Menu...");
                CreateShortcuts(installDir);
            }

            reportProgress(98, "Đang đăng ký ứng dụng với Windows Settings...");
            RegisterUninstallEntry(installDir);
            reportProgress(100, "Cài đặt hoàn tất!");
        }

        private static void RunCommand(string exe, string args, string workDir)
        {
            var psi = new ProcessStartInfo
            {
                FileName = exe,
                Arguments = args,
                WorkingDirectory = workDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true,
                StandardErrorEncoding = Encoding.UTF8
            };
            using (var p = Process.Start(psi))
            {
                string stderr = p.StandardError.ReadToEnd();
                p.WaitForExit();
                if (p.ExitCode != 0)
                {
                    throw new InvalidOperationException(stderr);
                }
            }
        }

        private static void CreateShortcuts(string installDir)
        {
            string appExe = Path.Combine(installDir, "VietDubStudio.exe");
            string uninstExe = Path.Combine(installDir, "Uninstall.exe");
            string desktopLnk = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "VietDub Studio.lnk"
            );
            string startDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Programs),
                "VietDub Studio"
            );
            Directory.CreateDirectory(startDir);
            string startAppLnk = Path.Combine(startDir, "VietDub Studio.lnk");
            string startUninstLnk = Path.Combine(startDir, "Uninstall VietDub Studio.lnk");

            string psScript = string.Format(
                "$ws = New-Object -ComObject WScript.Shell\r\n" +
                "$s1 = $ws.CreateShortcut('{0}'); $s1.TargetPath = '{1}'; $s1.WorkingDirectory = '{2}'; $s1.IconLocation = '{1},0'; $s1.Save()\r\n" +
                "$s2 = $ws.CreateShortcut('{3}'); $s2.TargetPath = '{1}'; $s2.WorkingDirectory = '{2}'; $s2.IconLocation = '{1},0'; $s2.Save()\r\n" +
                "$s3 = $ws.CreateShortcut('{4}'); $s3.TargetPath = '{5}'; $s3.WorkingDirectory = '{2}'; $s3.Save()\r\n",
                desktopLnk.Replace("'", "''"),
                appExe.Replace("'", "''"),
                installDir.Replace("'", "''"),
                startAppLnk.Replace("'", "''"),
                startUninstLnk.Replace("'", "''"),
                uninstExe.Replace("'", "''")
            );

            // Use -EncodedCommand (UTF-16LE Base64) so non-ASCII usernames/paths never get mangled by cmdline codepages
            string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(psScript));
            try
            {
                RunCommand("powershell.exe", "-NoProfile -ExecutionPolicy Bypass -EncodedCommand " + encoded, installDir);
            }
            catch
            {
                // Shortcut failure (e.g., restricted folder) should not abort an otherwise valid installation
            }
        }

        private static void RegisterUninstallEntry(string installDir)
        {
            string appExe = Path.Combine(installDir, "VietDubStudio.exe");
            string uninstExe = Path.Combine(installDir, "Uninstall.exe");
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(Program.UninstallRegKey))
            {
                if (key == null) return;
                key.SetValue("DisplayName", Program.AppName);
                key.SetValue("DisplayVersion", Program.AppVersion);
                key.SetValue("Publisher", "VietDub Studio");
                key.SetValue("InstallLocation", installDir);
                key.SetValue("DisplayIcon", appExe);
                key.SetValue("UninstallString", "\"" + uninstExe + "\"");
                key.SetValue("QuietUninstallString", "\"" + uninstExe + "\" --silent");
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }
    }

    internal sealed class SetupForm : Form
    {
        private readonly TextBox _dirBox;
        private readonly CheckBox _chkShortcut;
        private readonly CheckBox _chkLaunch;
        private readonly ProgressBar _progress;
        private readonly Label _statusLbl;
        private readonly Button _installBtn;
        private readonly Button _browseBtn;
        private readonly Button _cancelBtn;

        public SetupForm(string defaultDir)
        {
            Text = "Cài đặt VietDub Studio v" + Program.AppVersion;
            Width = 560;
            Height = 345;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(20, 21, 27);
            ForeColor = Color.FromArgb(232, 234, 240);

            var lblTitle = new Label
            {
                Text = "VietDub Studio — Bộ cài đặt độc lập (Offline)",
                Font = new Font("Segoe UI", 13f, FontStyle.Bold),
                ForeColor = Color.FromArgb(34, 211, 238),
                Location = new Point(22, 18),
                AutoSize = true
            };

            var lblSub = new Label
            {
                Text = "Tích hợp sẵn Python 3.12, AI lồng tiếng & FFmpeg — chạy ngay trên mọi máy Windows",
                Font = new Font("Segoe UI", 9.5f),
                ForeColor = Color.FromArgb(160, 166, 180),
                Location = new Point(22, 48),
                AutoSize = true
            };

            var lblDir = new Label
            {
                Text = "Chọn vị trí cài đặt (ổ C, ổ D hoặc thư mục bất kỳ):",
                Font = new Font("Segoe UI", 9.5f),
                Location = new Point(22, 84),
                AutoSize = true
            };

            _dirBox = new TextBox
            {
                Text = defaultDir,
                Location = new Point(22, 108),
                Width = 418,
                BackColor = Color.FromArgb(16, 17, 23),
                ForeColor = Color.White,
                BorderStyle = BorderStyle.FixedSingle
            };

            _browseBtn = new Button
            {
                Text = "Chọn thư mục...",
                Location = new Point(448, 106),
                Size = new Size(84, 26),
                BackColor = Color.FromArgb(36, 39, 51),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat
            };
            _browseBtn.FlatAppearance.BorderSize = 0;
            _browseBtn.Click += (s, e) =>
            {
                using (var fbd = new FolderBrowserDialog { SelectedPath = _dirBox.Text })
                {
                    if (fbd.ShowDialog() == DialogResult.OK)
                    {
                        string chosen = fbd.SelectedPath.TrimEnd('\\');
                        _dirBox.Text = chosen.EndsWith("VietDubStudio", StringComparison.OrdinalIgnoreCase)
                            ? chosen
                            : Path.Combine(chosen, "VietDubStudio");
                    }
                }
            };

            _chkShortcut = new CheckBox
            {
                Text = "Tạo biểu tượng trên Desktop và Start Menu",
                Checked = true,
                Location = new Point(22, 148),
                AutoSize = true
            };

            _chkLaunch = new CheckBox
            {
                Text = "Mở VietDub Studio ngay sau khi cài xong",
                Checked = true,
                Location = new Point(22, 174),
                AutoSize = true
            };

            _statusLbl = new Label
            {
                Text = "Sẵn sàng cài đặt (không cần Python hay cấu hình trước).",
                Font = new Font("Segoe UI", 9f),
                ForeColor = Color.FromArgb(180, 184, 197),
                Location = new Point(22, 210),
                Size = new Size(510, 20)
            };

            _progress = new ProgressBar
            {
                Location = new Point(22, 234),
                Size = new Size(510, 14),
                Minimum = 0,
                Maximum = 100,
                Value = 0,
                Visible = false
            };

            _installBtn = new Button
            {
                Text = "Cài đặt ngay",
                Location = new Point(302, 260),
                Size = new Size(130, 34),
                BackColor = Color.FromArgb(34, 211, 238),
                ForeColor = Color.FromArgb(6, 21, 26),
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold),
                FlatStyle = FlatStyle.Flat
            };
            _installBtn.FlatAppearance.BorderSize = 0;
            _installBtn.Click += OnInstallClicked;

            _cancelBtn = new Button
            {
                Text = "Đóng",
                Location = new Point(442, 260),
                Size = new Size(90, 34),
                BackColor = Color.FromArgb(36, 39, 51),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat
            };
            _cancelBtn.FlatAppearance.BorderSize = 0;
            _cancelBtn.Click += (s, e) => Close();

            Controls.AddRange(new Control[]
            {
                lblTitle, lblSub, lblDir, _dirBox, _browseBtn,
                _chkShortcut, _chkLaunch, _statusLbl, _progress,
                _installBtn, _cancelBtn
            });
        }

        private async void OnInstallClicked(object sender, EventArgs e)
        {
            string targetDir = _dirBox.Text.Trim();
            if (string.IsNullOrWhiteSpace(targetDir)) return;

            bool shortcuts = _chkShortcut.Checked;
            bool launchAfter = _chkLaunch.Checked;

            _installBtn.Enabled = false;
            _browseBtn.Enabled = false;
            _cancelBtn.Enabled = false;
            _progress.Visible = true;
            _progress.Value = 0;

            try
            {
                await Task.Run(() => InstallEngine.RunInstall(
                    targetDir,
                    shortcuts,
                    (pct, msg) => BeginInvoke((Action)(() =>
                    {
                        _progress.Value = Math.Max(0, Math.Min(100, pct));
                        _statusLbl.Text = msg;
                    }))
                ));

                MessageBox.Show(
                    "Cài đặt VietDub Studio thành công!\n\nThư mục: " + targetDir +
                    "\nCó thể mở bằng shortcut Desktop hoặc gỡ bỏ bằng Uninstall.exe.",
                    "VietDub Studio",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information
                );

                if (launchAfter)
                {
                    string exe = Path.Combine(targetDir, "VietDubStudio.exe");
                    if (File.Exists(exe))
                    {
                        Process.Start(new ProcessStartInfo { FileName = exe, WorkingDirectory = targetDir });
                    }
                }
                Close();
            }
            catch (Exception ex)
            {
                _progress.Visible = false;
                _installBtn.Enabled = true;
                _browseBtn.Enabled = true;
                _cancelBtn.Enabled = true;
                _statusLbl.Text = "Cài đặt thất bại.";
                MessageBox.Show("Lỗi cài đặt:\n" + ex.Message, "VietDub Studio - Lỗi", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }
    }
}
