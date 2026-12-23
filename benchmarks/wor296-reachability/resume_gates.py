"""One frozen-source rerun after user restores OSIA's account session.

No native window, input, authentication change or automatic retry. Existing
campaign results are never overwritten. Provider failures stop subsequent gates.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", choices=["six", "metamorphic", "visual", "exact", "scope", "af"], default="six")
    args = parser.parse_args()
    def hashes():
        files = [*(ROOT / "osia").rglob("*.py"), *(ROOT / "tests").glob("test_wor29*.py"), *OUT.glob("*.py")]
        return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    frozen = hashes()
    gates = [
        ("six", [str(OUT / "real_metamorphic.py"), "--six-original", "--output", str(OUT / "six-after-12.json")], "six-after-12"),
        ("metamorphic", [str(OUT / "real_metamorphic.py"), "--output", str(OUT / "metamorphic-final-12.json")], "metamorphic-final-12"),
        ("visual", [str(OUT / "real_visual_gate.py"), "--output", str(OUT / "visual-final-12.json")], "visual-final-12"),
        ("exact", [str(OUT / "exact_original_contract_12.py")], "exact-original-contract-final-12"),
        ("scope", [str(OUT / "exact_scope_contract_12.py")], "exact-scope-contract-final-12"),
        ("af", ["-m", "osia.wor292_semantic_loop_probe", "--cases", "A,B,C,D,E,F", "--output", str(OUT / "af-final-12.json")], "af-final-12"),
    ]
    gates = gates[next(i for i, gate in enumerate(gates) if gate[0] == args.start):]
    for name, command, stem in gates:
        if hashes() != frozen:
            raise SystemExit("source_changed_before_" + name)
        output = OUT / (stem + ".json")
        log_path = OUT / (stem + ".log")
        if output.exists() or log_path.exists():
            raise SystemExit("refusing_to_overwrite_" + name)
        print("GATE", name, flush=True)
        with log_path.open("w", encoding="utf-8") as log:
            result = subprocess.run([sys.executable, *command], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode or not output.exists():
            raise SystemExit("gate_process_failed_" + name)
        if hashes() != frozen:
            raise SystemExit("source_changed_during_" + name)
        data = json.loads(output.read_text(encoding="utf-8"))
        rows = data["cases"]
        rows = list(rows.values()) if isinstance(rows, dict) else rows
        print("DONE", name, len(rows), "passed", sum(bool(row.get("passed")) for row in rows), flush=True)
        if any("AccountProviderError" in str(row.get("result", {}).get("reason", ""))
               or "ChatGPT account turn" in str(row.get("reason", row.get("detail", "")))
               or row.get("error") == "AccountProviderError" for row in rows):
            raise SystemExit("provider_interruption_" + name)


if __name__ == "__main__":
    main()
