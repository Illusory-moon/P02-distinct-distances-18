"""Compile search_engine.cpp -> runner/build/worker.exe (same recipe as bench_wallclock.compile_cpp).

Standalone so the runner does not import any other project module.
"""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBLEM = HERE.parent
BUILD = HERE / "build"


def compile_cpp(directory=BUILD):
    vswhere = (Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio"
               / "Installer" / "vswhere.exe")
    install = subprocess.check_output([
        str(vswhere), "-latest", "-products", "*", "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property",
        "installationPath"], text=True).strip()
    vcvars = Path(install) / "VC/Auxiliary/Build/vcvars64.bat"
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "build.cmd"
    script.write_text(f'@call "{vcvars}" >nul\n@if errorlevel 1 exit /b 1\n'
                      f'@cl /nologo /O2 /EHsc /std:c++20 /arch:AVX2 '
                      f'"{PROBLEM / "search_engine.cpp"}" /Fe:worker.exe\n')
    subprocess.run(["cmd", "/d", "/c", "build.cmd"], cwd=directory, check=True)
    return directory / "worker.exe"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    exe = compile_cpp()
    print(f"built {exe}")
