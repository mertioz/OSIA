"""Reproduce adjacent failures on original modules, using headless test browsers."""
import argparse
import hashlib
import importlib.abc
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--original", action="store_true")
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    initial = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))["source_files"]
    if args.original:
        archive = zipfile.ZipFile(OUT / "source-before.zip")
        originals = {}
        for name, digest in initial.items():
            if name.startswith("osia/") and hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest:
                data = archive.read(name)
                assert hashlib.sha256(data).hexdigest() == digest
                originals[name[:-3].replace("/", ".")] = (name, data)
        class OriginalModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
            def find_spec(self, fullname, path=None, target=None):
                return importlib.util.spec_from_loader(fullname, self) if fullname in originals else None
            def create_module(self, spec):
                return None
            def exec_module(self, module):
                name, data = originals[module.__name__]
                module.__file__ = str(ROOT/name)
                exec(compile(data, module.__file__, "exec"), module.__dict__)
        sys.meta_path.insert(0, OriginalModules())
        print("Original modules SHA verified:", sorted(originals), flush=True)
    original_popen = subprocess.Popen
    class HeadlessBrowserProcess(original_popen):
        def __init__(self, command, *positional, **keywords):
            if isinstance(command, (tuple, list)) and any(str(x).startswith("--remote-debugging-port=") for x in command):
                command = [command[0], "--headless=new", *command[1:]]
            super().__init__(command, *positional, **keywords)
    subprocess.Popen = HeadlessBrowserProcess
    import pytest
    return pytest.main([
        str(ROOT / "tests/test_wor186_browser.py")+"::test_real_single_dispatch_popup_dialog_upload_and_download",
        str(ROOT / "tests/test_wor262_attempt_effect.py")+"::test_reconciliation_suspension_05_real_coordinator_resolves_and_advances",
        "-q", "--tb=short",
    ])


if __name__ == "__main__":
    raise SystemExit(main())
