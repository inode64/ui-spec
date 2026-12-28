"""Build the directory upload from the same skill used by both Git marketplaces."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "skills"
SKILL = Path("skills/ui-spec")


def pack(destination: Path) -> Path:
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    version = package["version"]
    archive = destination / f"ui-spec-plugin-{version}.zip"
    files = {
        Path("README.md"): PLUGIN / "README.md",
        Path("LICENSE"): ROOT / "LICENSE",
        Path("assets/icon.png"): PLUGIN / "assets/icon.png",
    }
    for entry in package["files"]:
        if entry.startswith(f"{SKILL.as_posix()}/"):
            for path in ROOT.glob(entry):
                files[path.relative_to(ROOT)] = path
    manifests: dict[Path, str] = {}
    for folder in (".claude-plugin", ".codex-plugin"):
        manifest = Path(folder) / "plugin.json"
        data = json.loads((PLUGIN / manifest).read_text(encoding="utf-8"))
        if data["version"] != version:
            raise ValueError(f"{manifest} must match package version {version}")
        # Git installations start inside skills/. Uploads expect skills/ inside the archive.
        data["skills"] = "./skills/"
        manifests[manifest] = json.dumps(data, indent=2) + "\n"
    # Opening the archive empties the previous one, so every check comes before.
    with ZipFile(archive, "w") as bundle:
        for manifest, text in manifests.items():
            bundle.writestr(ZipInfo(manifest.as_posix()), text, ZIP_DEFLATED)
        for name, path in sorted(files.items()):
            bundle.writestr(ZipInfo(name.as_posix()), path.read_bytes(), ZIP_DEFLATED)
    return archive


if __name__ == "__main__":
    print(pack(Path.cwd()).name)
