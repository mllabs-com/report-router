#!/usr/bin/env python3
"""Build the separate public extension and companion archives."""

import argparse
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
EXTENSION_FILES = (
    "background.js", "core.js", "manifest.json", "marker.html", "marker.js",
    "popup.html", "popup.js", "style.css",
)


def icon(size):
    image = Image.new("RGBA", (128, 128))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 123, 123), radius=27, fill="#17233b")
    draw.rounded_rectangle((23, 31, 89, 95), radius=9, outline="#f1f2f4", width=7)
    draw.line((24, 49, 86, 49), fill="#f1f2f4", width=5)
    draw.line((52, 72, 107, 72), fill="#7cd96b", width=9)
    draw.line((92, 57, 108, 72, 92, 87), fill="#7cd96b", width=9, joint="curve")
    scaled = image.resize((size, size), Image.Resampling.LANCZOS)
    data = io.BytesIO()
    scaled.save(data, format="PNG")
    return data.getvalue()


def archive(path, members):
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as package:
        for name, data in sorted(members.items()):
            entry = ZipInfo(name, date_time=(2026, 12, 7, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if name == "report-router" else 0o100644) << 16
            package.writestr(entry, data, compress_type=ZIP_DEFLATED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new output directory")
    args = parser.parse_args()
    output = args.output
    extension = {
        name: (ROOT / "extension" / name).read_bytes() for name in EXTENSION_FILES
    }
    manifest = json.loads(extension["manifest.json"])
    if set(manifest) & {"key", "externally_connectable", "host_permissions",
                        "content_scripts", "web_accessible_resources"}:
        parser.error("the public manifest must use only its bundled local entry points")
    if manifest.get("optional_host_permissions") != ["file:///*"]:
        parser.error("the public manifest must only request optional file access")
    companion = {
        "PRIVACY.md": (ROOT / "PRIVACY.md").read_bytes(),
        "README.md": (ROOT / "README.md").read_bytes(),
        "report-router": (ROOT / "report-router").read_bytes(),
    }
    for size in (16, 32, 48, 128):
        extension[f"icons/{size}.png"] = icon(size)
    output.mkdir(parents=True)
    for name, data in extension.items():
        unpacked = output / "extension" / name
        unpacked.parent.mkdir(parents=True, exist_ok=True)
        unpacked.write_bytes(data)
    version = manifest["version"]
    archive(output / f"mllabs-report-router-{version}.zip", extension)
    archive(output / f"mllabs-report-router-linux-{version}.zip", companion)


if __name__ == "__main__":
    main()
