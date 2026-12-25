# Turns generated C++ into a program with the C++ compiler of this computer, and caches the result

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from codegen import RUNTIME_DIR

CACHE_NAME = "__cmmcache__"
SOURCE_DIR = Path(__file__).parent
EXE = ".exe" if os.name == "nt" else ".out"


class ToolchainError(Exception):
    pass


@dataclass
class CppCompiler:
    path: str
    flags: list[str]
    is_msvc: bool = False
    env: dict[str, str] = field(default_factory=dict)  # added to the normal environment

    def command(self, cpp: Path, exe: Path) -> list[str]:
        if self.is_msvc:
            return [self.path, *self.flags, f"/I{RUNTIME_DIR}", str(cpp), f"/Fe{exe}", f"/Fo{exe.with_suffix('.obj')}"]
        return [self.path, *self.flags, f"-I{RUNTIME_DIR}", str(cpp), "-o", str(exe)]


def find_compiler() -> CppCompiler:
    compiler = find_visual_studio() if os.name == "nt" else None
    if compiler is not None:
        return compiler
    for name in ("g++", "clang++"):
        path = shutil.which(name)
        if path:
            return CppCompiler(path, ["-std=c++20", "-O2", "-w"])
    if os.name == "nt":
        hint = "Install Visual Studio with the 'Desktop development with C++' workload."
    else:
        hint = "Install g++ or clang++, for example with: sudo apt install g++ (macOS: xcode-select --install)"
    raise ToolchainError(f"no C++ compiler found. {hint}")


def find_visual_studio() -> CppCompiler | None:
    """Find cl.exe with its headers and libraries.

    Microsoft's own setup script (vcvars64.bat) gives the same folders but takes seconds to run.
    """
    import winreg

    vswhere = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.is_file():
        return None
    component = "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
    command = [vswhere, "-latest", "-products", "*", "-requires", component, "-property", "installationPath", "-utf8"]
    found = subprocess.run(command, capture_output=True, encoding="utf-8").stdout.strip()
    if not found:
        return None
    tools = newest(Path(found) / "VC/Tools/MSVC", "bin/Hostx64/x64/cl.exe")
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows Kits\Installed Roots",
                            access=winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as key:
            kits = Path(winreg.QueryValueEx(key, "KitsRoot10")[0])
    except OSError:
        return None
    headers = newest(kits / "Include", "um/windows.h")
    if tools is None or headers is None:
        return None
    libraries = kits / "Lib" / headers.name
    include = [tools / "include", *(headers / part for part in ("ucrt", "um", "shared"))]
    lib = [tools / "lib/x64", libraries / "ucrt/x64", libraries / "um/x64"]
    return CppCompiler(
        path=str(tools / "bin/Hostx64/x64/cl.exe"),
        # /F: a larger stack than the usual 1 MB, so deep recursion reaches our own limit first
        flags=["/nologo", "/std:c++20", "/EHsc", "/O2", "/utf-8", "/W0", "/F67108864"],
        is_msvc=True,
        env={"INCLUDE": ";".join(map(str, include)), "LIB": ";".join(map(str, lib))},
    )


def newest(folder: Path, needed: str) -> Path | None:
    """The version folder with the highest number that contains the needed file."""
    if not folder.is_dir():
        return None
    versions = [v for v in folder.iterdir() if (v / needed).is_file()]
    return max(versions, key=lambda v: [int(n) for n in re.findall(r"\d+", v.name)], default=None)


def build_id(source: str, compiler: CppCompiler) -> str:
    """Changes whenever the program, C-- itself or the C++ compiler changes."""
    digest = hashlib.sha256()
    own_files = sorted([*SOURCE_DIR.rglob("*.py"), *RUNTIME_DIR.glob("*.hpp")])
    stat = os.stat(compiler.path)
    parts = [source, repr(compiler), f"{stat.st_size} {stat.st_mtime_ns}", *(f.read_text("utf-8") for f in own_files)]
    for part in parts:
        data = part.encode("utf-8")
        digest.update(f"{len(data)}:".encode() + data)
    return digest.hexdigest()[:16]


def build(source_file: Path, source: str, generate) -> Path:
    """The program for a C-- file: the cached one if nothing changed, else a new one.

    'generate' returns the C++ code, and is only called when it is needed.
    """
    compiler = find_compiler()
    cache = source_file.resolve().parent / CACHE_NAME
    exe = cache / f"{source_file.stem}-{build_id(source, compiler)}{EXE}"
    if exe.is_file():
        return exe

    code = generate()
    try:
        cache.mkdir(exist_ok=True)
        # built in a private folder and then moved, so an interrupted build is never mistaken for a good one
        with tempfile.TemporaryDirectory(dir=cache, prefix="build-", ignore_cleanup_errors=True) as folder:
            cpp = exe.with_suffix(".cpp")
            cpp.write_text(code, "utf-8")
            new_exe = Path(folder) / f"program{EXE}"
            result = subprocess.run(
                compiler.command(cpp, new_exe), env={**os.environ, **compiler.env}, cwd=folder,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
            )
            if result.returncode != 0:
                log = exe.with_suffix(".log")
                log.write_text(result.stdout, "utf-8")
                raise ToolchainError(
                    "internal compiler error: the generated C++ did not compile. This is a bug in C--, not in your"
                    f" program.\n  C++ code: {cpp}\n  C++ compiler output: {log}"
                )
            try:
                os.replace(new_exe, exe)
            except PermissionError:
                if not exe.is_file():  # otherwise another run finished the same build first
                    raise
    except OSError as error:
        raise ToolchainError(f"cannot build in {cache}: {error.strerror}") from error
    remove_old_builds(source_file.stem, exe)
    return exe


def remove_old_builds(stem: str, current: Path) -> None:
    ours = re.compile(re.escape(stem) + r"-[0-9a-f]{16}\.(cpp|log|exe|out)")
    for file in current.parent.iterdir():
        if ours.fullmatch(file.name) and file.stem != current.stem:
            try:
                file.unlink()
            except OSError:
                pass  # still running; a later build removes it
