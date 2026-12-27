"""Build an offline or HTTPS directory from reviewed theme sources (Python 3.11+)."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
ID = re.compile(r"[a-z][a-z0-9-]*(?:\.[a-z0-9-]+)*")
VERSION = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", re.ASCII)


def require(value, message):
    if not value:
        raise ValueError(message)


def read(root, name, limit):
    path = root / name
    require(not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(root.resolve()),
            f"Expected a regular file in {root}: {name}")
    require(0 < path.stat().st_size <= limit, f"Invalid size for {path}")
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n").encode()


def text(data, key, cap):
    value = data.get(key)
    require(isinstance(value, str) and value.strip() and len(value.encode()) <= cap
            and value.isprintable(), f"Invalid {key}")
    return value


def package(folder, dest, checker, seen):
    manifest = read(folder, "plugin.toml", 32768)
    data = tomllib.loads(manifest.decode())
    listing = tomllib.loads(read(folder, "listing.toml", 4096).decode())
    pid = text(data, "id", 100)
    version = text(data, "version", 32)
    require(ID.fullmatch(pid) and "." in pid and not pid.startswith("lucid.") and pid == folder.name,
            f"Expected a namespaced plugin ID matching {folder}")
    require(VERSION.fullmatch(version) and max(map(int, version.split("."))) < 2**32, "Invalid version")
    require(set(data) == {"name", "id", "version", "description", "api", "capabilities", "contributes"}
            and data["api"] == "2.0.0" and data["capabilities"] == [], "Only API 2.0.0 themes are supported")
    parts = data["contributes"]
    require(parts and parts.keys() <= {"themes", "color_schemes"}, "Invalid contributions")
    files = {"plugin.toml": manifest}
    kind = "scheme"
    palette = ""
    for group, entries in parts.items():
        require(isinstance(entries, list) and entries, f"Empty {group}")
        for item in entries:
            rid, path = item["id"], item["path"]
            require(set(item) == {"id", "path"} and len(rid) <= 100 and ID.fullmatch(rid)
                    and not rid.startswith("lucid.") and (group, rid) not in seen, f"Invalid or duplicate ID {rid}")
            seen.add((group, rid))
            pattern = r"themes/[a-z0-9-]+\.theme\.json" if group == "themes" else r"schemes/[a-z0-9-]+\.(?:icls|scheme\.json)"
            require(re.fullmatch(pattern, path) and path not in files, f"Invalid resource {path}")
            payload = files[path] = read(folder, path, 65536)
            if path.endswith(".icls"):
                require(b"<!" not in payload and ET.fromstring(payload).tag == "scheme", "Expected a color scheme")
            else:
                obj = json.loads(payload)
                require(isinstance(obj, dict) and obj, f"Invalid {path}")
                if group == "themes":
                    require(isinstance(obj.get("dark"), bool) and isinstance(obj.get("ui"), dict), "Missing theme UI")
                    if kind == "scheme":
                        kind = "dark" if obj["dark"] else "light"
                        colors = obj.get("colors", {})
                        swatches = [colors.get(key, "") for key in ("bg1", "bg3", "accent", "focusRing", "fg")]
                        if all(re.fullmatch(r"#[0-9A-Fa-f]{6}", c) for c in swatches):
                            palette = "".join(swatches)
    require(len(files) <= 33, "Too many resources")
    out = dest / f"{pid}-{version}.lucidplugin"
    with ZipFile(out, "w") as archive:
        for path, payload in sorted(files.items()):
            entry = ZipInfo(path, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, payload)
    if checker:
        subprocess.run([str(checker), "check", str(out)], check=True)
    return dict(id=pid, name=text(data, "name", 96), version=version, description=text(data, "description", 512),
                api=data["api"], kind=kind, palette=palette, author=text(listing, "author", 96),
                notes=text(listing, "notes", 512), package=out.name, sha256=hashlib.sha256(out.read_bytes()).hexdigest())


def build(root, output, checker=None):
    folders = sorted(root.iterdir())
    require(0 < len(folders) <= 512 and all(f.is_dir() and not f.is_symlink() for f in folders),
            "Expected between 1 and 512 plugin folders")
    output.mkdir(parents=True, exist_ok=True)
    seen = set()
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        records = [package(folder, stage, checker, seen) for folder in folders]
        index = json.dumps({"schema": "lucid-marketplace-v1", "plugins": records}, indent=2, ensure_ascii=False) + "\n"
        require(len(index.encode()) <= 1024 * 1024, "Index too large")
        (stage / "index.json").write_bytes(index.encode())
        for record in records:
            (stage / record["package"]).replace(output / record["package"])
        (stage / "index.json").replace(output / "index.json")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--checker", type=Path, help="Also run the native lucid-plugin executable on each archive")
    args = parser.parse_args()
    built = build(ROOT / "plugins", args.out, args.checker)
    print(f"Built {len(built)} plugins in {args.out.resolve()}")
