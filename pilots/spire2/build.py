"""Build host-linked mod packages in a separate directory, without installing them."""
import argparse
import json
from pathlib import Path
import subprocess
import zipfile

MODS = ("WorkbenchFocusClock", "WorkbenchReviewPrompts")
HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("game_data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--contract-check", action="store_true")
    args = parser.parse_args()
    game_data = args.game_data.resolve(strict=True)
    output = args.output.resolve()
    needed = ("GodotSharp.dll",) if args.contract_check else ("GodotSharp.dll", "sts2.dll")
    for name in needed:
        if not (game_data/name).is_file():
            parser.error(f"Required host reference missing: {game_data/name}")

    for mod in MODS:
        manifest = HERE/(mod+".json")
        spec = json.loads(manifest.read_text(encoding="utf-8"))
        if spec["id"] != mod or not spec["has_dll"] or spec["has_pck"]:
            raise ValueError(f"Unexpected manifest for {mod}")
        work = output/"build"/mod
        binary = work/"output"
        subprocess.run(["dotnet","build",str(HERE/"PracticeMods.csproj"),"-c","Release",
                        f"-p:Mod={mod}",f"-p:GameDataDir={game_data}",
                        f"-p:ContractCheck={str(args.contract_check).lower()}",
                        "--artifacts-path",str(work),"--output",str(binary)], check=True)
        dll = binary/(mod+".dll")
        if not dll.is_file():
            raise RuntimeError(f"Assembly missing: {dll}")
        if args.contract_check:
            print(f"Compile-only contract passed for {mod}.")
            continue
        package = output/(mod+".zip")
        with zipfile.ZipFile(package,"w",compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(manifest,f"{mod}/{manifest.name}")
            archive.write(dll,f"{mod}/{dll.name}")
        print(package)


if __name__ == "__main__":
    main()
