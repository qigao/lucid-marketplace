"""Build an offline or HTTPS directory from reviewed theme sources (Python 3.11+)."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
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


RESERVED = {
    "themes": {"darcula", "classic-light", "islands-dark", "islands-light", "one-dark", "nord",
               "solarized-dark", "solarized-light", "gruvbox-dark"},
    "color_schemes": {"inherit", "darcula", "intellij-light", "monokai", "dracula", "one-dark",
                      "nord", "solarized-dark", "solarized-light", "gruvbox-dark"},
}
HEX = re.compile(r"#(?:[a-fA-F0-9]{3}|[a-fA-F0-9]{6}|[a-fA-F0-9]{8})")


def identifier(value):
    return (isinstance(value, str) and len(value) <= 100 and ID.fullmatch(value)
            and not value.startswith("lucid.")
            and not re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9]", value.split(".")[0]))


def validate_theme(obj, schemes):
    require(isinstance(obj.get("dark"), bool) and isinstance(obj.get("ui"), dict), "Missing theme UI")
    require(isinstance(obj.get("islands", False), bool) and isinstance(obj.get("author", ""), str),
            "Invalid islands or author property")
    ref = obj.get("editorScheme", "")
    require(isinstance(ref, str), "editorScheme must be a string")
    path = ref.removeprefix("/")
    if "/" in path or path.lower().endswith((".icls", ".xml", ".json")):
        require(path in schemes, f"Undeclared editorScheme {ref}")

    colors = obj.get("colors", {})
    require(isinstance(colors, dict) and all(isinstance(v, str) for v in colors.values()), "Invalid palette")

    def resolve(value):
        for _ in range(16):
            if HEX.fullmatch(value.strip()):
                return
            require(value in colors, f"Unknown color {value}")
            value = colors[value]
        raise ValueError(f"Cyclic or excessively long color alias {value}")

    def visit(node, depth):
        require(depth <= 8, "Theme UI nesting exceeds limit")
        for key, value in node.items():
            if isinstance(value, dict):
                visit(value, depth + 1)
            elif isinstance(value, str) and (value.startswith("#") or value in colors
                                             or (depth == 0 and re.fullmatch(r"[a-z-]+", key))):
                resolve(value)

    for color in colors.values():
        resolve(color)
    visit(obj["ui"], 0)


def scheme_color(value):
    require(isinstance(value, str) and HEX.fullmatch("#" + value.strip().removeprefix("#")),
            f"Invalid scheme color {value}")


def validate_scheme(obj):
    colors, attributes = obj.get("colors", {}), obj.get("attributes", {})
    require(isinstance(colors, dict) and isinstance(attributes, dict), "Invalid scheme options")
    for value in colors.values():
        scheme_color(value)
    for value in attributes.values():
        if isinstance(value, str):
            scheme_color(value)
        else:
            require(isinstance(value, dict), "Invalid scheme attribute")
            for key, color in value.items():
                if key.lower() in ("foreground", "background"):
                    scheme_color(color)


def validate_icls(payload):
    require(b"<!" not in payload, "Unexpected XML declaration")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise ValueError("Malformed scheme XML") from error
    require(root.tag == "scheme" and root.get("name", "").strip(), "Expected a named color scheme")
    nodes = [root]
    for _ in range(17):
        nodes = [child for parent in nodes for child in parent]
    require(not nodes, "Color scheme XML nesting exceeds limit")
    for option in root.findall("./colors/option"):
        if option.get("value"):
            scheme_color(option.get("value"))
    for option in root.findall("./attributes/option/value/option"):
        if option.get("name") in ("FOREGROUND", "BACKGROUND") and option.get("value"):
            scheme_color(option.get("value"))


def package(folder, dest, checker, seen):
    manifest = read(folder, "plugin.toml", 32768)
    data = tomllib.loads(manifest.decode())
    listing = tomllib.loads(read(folder, "listing.toml", 4096).decode())
    pid = text(data, "id", 100)
    version = text(data, "version", 32)
    require(identifier(pid) and "." in pid and pid == folder.name,
            f"Expected a namespaced plugin ID matching {folder}")
    require(VERSION.fullmatch(version) and max(map(int, version.split("."))) < 2**32, "Invalid version")
    require(set(data) == {"name", "id", "version", "description", "api", "capabilities", "contributes"}
            and data["api"] == "2.0.0" and data["capabilities"] == [], "Only API 2.0.0 themes are supported")
    parts = data["contributes"]
    require(isinstance(parts, dict) and parts and parts.keys() <= {"themes", "color_schemes"}, "Invalid contributions")
    files = {"plugin.toml": manifest}
    kind = "scheme"
    palette = ""
    for group, entries in parts.items():
        require(isinstance(entries, list) and 1 <= len(entries) <= 16, f"Expected 1 to 16 entries in {group}")
        require(all(isinstance(item, dict) and set(item) == {"id", "path"} and isinstance(item["path"], str)
                    for item in entries), f"Invalid entries in {group}")
    schemes = {item["path"] for item in parts.get("color_schemes", [])}
    for group, entries in parts.items():
        for item in entries:
            rid, path = item["id"], item["path"]
            require(identifier(rid) and rid not in RESERVED[group] and (group, rid) not in seen,
                    f"Invalid or duplicate ID {rid}")
            seen.add((group, rid))
            pattern = r"themes/[a-z0-9-]+\.theme\.json" if group == "themes" else r"schemes/[a-z0-9-]+\.(?:icls|scheme\.json)"
            require(len(path) <= 256 and re.fullmatch(pattern, path) and path not in files, f"Invalid resource {path}")
            payload = files[path] = read(folder, path, 65536)
            if path.endswith(".icls"):
                validate_icls(payload)
            else:
                obj = json.loads(payload)
                require(isinstance(obj, dict) and obj, f"Invalid {path}")
                require(isinstance(obj.get("name"), str) and obj["name"].strip(), f"Missing name in {path}")
                if group == "color_schemes":
                    validate_scheme(obj)
                else:
                    validate_theme(obj, schemes)
                    if kind == "scheme":
                        kind = "dark" if obj["dark"] else "light"
                        colors = obj.get("colors", {})
                        swatches = [colors.get(key, "") for key in ("bg1", "bg3", "accent", "focusRing", "fg")]
                        if all(re.fullmatch(r"#[0-9A-Fa-f]{6}", c) for c in swatches):
                            palette = "".join(swatches)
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


def check_releases(previous, records):
    by_id = {item["id"]: item for item in previous}
    for item in records:
        old = by_id.get(item["id"])
        if old:
            version = tuple(map(int, item["version"].split(".")))
            prior = tuple(map(int, old["version"].split(".")))
            require(version >= prior, f"Cannot downgrade {item['id']} from {old['version']}")
            require(version != prior or item["sha256"] == old["sha256"],
                    f"Changed {item['id']} package requires a new version")


def check_history(base, records, root=ROOT):
    require(re.fullmatch(r"[0-9a-f]{40}", base), "Expected a base commit SHA")
    if base == "0" * 40:
        return  # First push to a branch has no previous commit.

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    changed = git("diff", "--name-only", "--no-renames", "--diff-filter=MDT",
                  base, "HEAD", "--", "catalog/*.lucidplugin")
    require(not changed, f"Published packages must be retained unchanged: {changed.decode()}")
    previous = json.loads(git("show", f"{base}:catalog/index.json"))
    check_releases(previous["plugins"], records)


def build(root, output, checker=None, base=None):
    folders = sorted(root.iterdir())
    require(0 < len(folders) <= 512 and all(f.is_dir() and not f.is_symlink() for f in folders),
            "Expected between 1 and 512 plugin folders")
    output.mkdir(parents=True, exist_ok=True)
    seen = set()
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        records = [package(folder, stage, checker, seen) for folder in folders]
        if base:
            check_history(base, records)
        published = output / "index.json"
        if published.exists():
            check_releases(json.loads(published.read_bytes())["plugins"], records)
        for record in records:
            path = output / record["package"]
            if path.exists():
                require(path.read_bytes() == (stage / path.name).read_bytes(),
                        f"Changing {path.name} requires a new version")
        index = json.dumps({"schema": "lucid-marketplace-v1", "plugins": records}, indent=2, ensure_ascii=False) + "\n"
        require(len(index.encode()) <= 1024 * 1024, "Index too large")
        (stage / "index.json").write_bytes(index.encode())
        for record in records:
            target = output / record["package"]
            if not target.exists():
                (stage / target.name).replace(target)
        (stage / "index.json").replace(output / "index.json")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--checker", type=Path, help="Also run the native lucid-plugin executable on each archive")
    parser.add_argument("--base", help="Verify published releases against this Git commit")
    args = parser.parse_args()
    checker = args.checker or shutil.which("lucid-plugin")
    if args.out.resolve() == (ROOT / "catalog").resolve() and not checker:
        parser.error("Publishing to catalog requires --checker or lucid-plugin on PATH")
    built = build(ROOT / "plugins", args.out, checker, args.base)
    print(f"Built {len(built)} plugins in {args.out.resolve()}")
