"""Build 100% standalone single-file Windows installer (dist/VietDubStudio_Setup.exe) & Uninstall.exe."""

from __future__ import annotations

from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
ICON = ROOT / "assets" / "vietdub.ico"
BUILD_DIR = ROOT / "build"
DIST_DIR = ROOT / "dist"


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{res.stdout}\n{res.stderr}")


def _compile_cs(
    source: Path,
    output_exe: Path,
    extra_flags: list[str] | None = None,
) -> None:
    if not CSC.exists():
        raise FileNotFoundError(f".NET Framework csc.exe not found at {CSC}")
    cmd = [
        str(CSC),
        "/nologo",
        "/target:winexe",
        "/platform:x64",
        "/optimize+",
        f"/win32icon:{ICON}",
        "/r:System.Windows.Forms.dll",
        "/r:System.Drawing.dll",
        *(extra_flags or []),
        f"/out:{output_exe}",
        str(source),
    ]
    _run(cmd)


def _add_dir_to_zip(
    zf: zipfile.ZipFile,
    src_dir: Path,
    arc_prefix: str,
    exclude_parts: set[str] | None = None,
) -> int:
    exclude = exclude_parts if exclude_parts is not None else {"__pycache__", ".pytest_cache", ".git"}
    count = 0
    for item in src_dir.rglob("*"):
        if any(part in exclude for part in item.parts):
            continue
        if item.is_file():
            rel = item.relative_to(src_dir)
            zf.write(item, str(Path(arc_prefix) / rel))
            count += 1
    return count


def main() -> int:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    print("1/4 Compiling VietDubStudio.exe & Uninstall.exe...")
    launcher_exe = ROOT / "VietDubStudio.exe"
    uninstall_exe = ROOT / "Uninstall.exe"
    _compile_cs(ROOT / "launcher" / "VietDubStudioLauncher.cs", launcher_exe)
    _compile_cs(ROOT / "installer" / "Uninstaller.cs", uninstall_exe)
    shutil.copy2(uninstall_exe, DIST_DIR / "Uninstall.exe")

    # Locate standalone CPython 3.12 base installation (sys._base_executable) + .venv site-packages
    venv_python = ROOT / ".venv" / "Scripts" / "python.exe"
    base_prefix_out = subprocess.check_output(
        [str(venv_python), "-c", "import sys; print(sys.base_prefix)"],
        text=True,
    ).strip()
    base_python_dir = Path(base_prefix_out)
    site_packages_dir = ROOT / ".venv" / "Lib" / "site-packages"
    if not (base_python_dir / "pythonw.exe").exists():
        raise FileNotFoundError(f"Standalone pythonw.exe not found in {base_python_dir}")
    if not site_packages_dir.exists():
        raise FileNotFoundError(f"site-packages not found at {site_packages_dir}")

    print(f"2/4 Packaging standalone Python ({base_python_dir.name}) + site-packages + FFmpeg + app...")
    payload_zip = BUILD_DIR / "payload.zip"
    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for folder in ("core", "ai", "ui", "assets", "launcher", "docs"):
            p = ROOT / folder
            if p.exists():
                _add_dir_to_zip(zf, p, folder)

        vieneu_src = ROOT / "third_party" / "VieNeu-TTS" / "src"
        if vieneu_src.exists():
            _add_dir_to_zip(zf, vieneu_src, "third_party/VieNeu-TTS/src")

        for fname in (
            "main.py",
            "VietDubStudio.exe",
            "Uninstall.exe",
            "run_windows.bat",
            "build_exe.bat",
            "requirements.txt",
            "requirements-optional.txt",
            "pyproject.toml",
            ".env.example",
            "README.md",
        ):
            fp = ROOT / fname
            if fp.exists():
                zf.write(fp, fname)

        for tool_name in ("ffmpeg", "ffprobe"):
            found = shutil.which(tool_name)
            if found and Path(found).exists():
                zf.write(found, f"bin/{Path(found).name}")

        # Portable Python 3.12 runtime (excluding its own empty site-packages/test/idlelib/tkinter)
        py_files = 0
        skip_py_dirs = {"__pycache__", "test", "tests", "idlelib", "turtledemo", "ensurepip", "venv"}
        for item in base_python_dir.rglob("*"):
            rel = item.relative_to(base_python_dir)
            if any(part in skip_py_dirs for part in rel.parts):
                continue
            if rel.parts[:2] == ("Lib", "site-packages"):
                continue
            if item.is_file():
                zf.write(item, str(Path("runtime") / rel))
                py_files += 1

        # Pre-installed .venv site-packages inside runtime/Lib/site-packages
        sp_exclude = {"__pycache__", ".pytest_cache", "pytest", "_pytest", "pip", "pluggy"}
        sp_files = _add_dir_to_zip(zf, site_packages_dir, "runtime/Lib/site-packages", exclude_parts=sp_exclude)
        print(f"    Bundled {py_files} Python runtime files + {sp_files} site-packages files")

    zip_mb = payload_zip.stat().st_size / (1024 * 1024)
    print(f"    payload.zip size: {zip_mb:.1f} MB")

    print("3/4 Compiling Setup stub & appending payload.zip -> dist/VietDubStudio_Setup.exe...")
    stub_exe = BUILD_DIR / "SetupStub.exe"
    setup_exe = DIST_DIR / "VietDubStudio_Setup.exe"
    _compile_cs(
        ROOT / "installer" / "SetupInstaller.cs",
        stub_exe,
        extra_flags=[
            "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll",
        ],
    )

    with open(setup_exe, "wb") as out_f:
        stub_bytes = stub_exe.read_bytes()
        payload_offset = len(stub_bytes)
        out_f.write(stub_bytes)
        with open(payload_zip, "rb") as pz:
            shutil.copyfileobj(pz, out_f, length=4 * 1024 * 1024)
        out_f.write(struct.pack("<q4s", payload_offset, b"VDSP"))

    setup_mb = setup_exe.stat().st_size / (1024 * 1024)
    print(f"4/4 Done! Standalone Installer: {setup_exe} ({setup_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
