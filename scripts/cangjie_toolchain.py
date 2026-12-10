"""Cangjie 1.0.5 compiler setup, adapted from danghica/cjr-minus tests/native_printer.py."""
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess

def toolchain(work):
    candidates = [os.environ.get("CJC"), shutil.which("cjc"),
                  str(Path.home() / "cangjiebuild/software/cangjie/bin/cjc")]
    compiler = next((Path(c) for c in candidates if c and Path(c).is_file()), None)
    if compiler is None:
        raise RuntimeError("Cangjie compiler not found; set CJC to the Cangjie 1.0.5 compiler")
    home = Path(os.environ.get("CANGJIE_HOME", str(compiler.parent.parent)))
    env = dict(os.environ, CANGJIE_HOME=str(home))
    if platform.system() == "Darwin":
        env["DYLD_LIBRARY_PATH"] = str(home / "runtime/lib/darwin_aarch64_cjnative")
        if not env.get("SDKROOT"):
            sdk = Path(subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip())
            # Cangjie 1.0.5's linker predates newer macOS TAPI target spellings.
            # Adapt only a temporary copy, as the upstream runtime harness does.
            compat = work / "sdk"
            for stub in (sdk / "usr/lib").rglob("*.tbd"):
                if stub.is_symlink():
                    continue
                target = compat / stub.relative_to(sdk)
                target.parent.mkdir(parents=True, exist_ok=True)
                text = re.sub(r"arm64e\.x1-[\w]+\s*,?\s*", "", stub.read_text())
                text = re.sub(r",\s*\]", " ]", text).replace("arm64e-", "arm64-")
                target.write_text(text)
            link = compat / "usr/lib/libSystem.tbd"
            if not link.exists():
                link.symlink_to("libSystem.B.tbd")
            env["SDKROOT"] = str(compat)
    version = subprocess.check_output([str(compiler), "--version"], env=env, text=True).strip()
    if "1.0.5" not in version:
        raise RuntimeError(f"Cangjie 1.0.5 required, found {version}")
    print(version, flush=True)
    return compiler, env
