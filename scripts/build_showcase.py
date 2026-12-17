"""Build the offline product guide, interactive demo and PDF."""

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "showcase"


def build():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--web-only", action="store_true", help="skip Chromium checks and PDF export"
    )
    parser.add_argument(
        "--refresh-screens", action="store_true", help="recapture the demo in Chromium"
    )
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    subprocess.run(["npm", "run", "build:demo"], cwd=ROOT / "frontend", check=True)
    if args.refresh_screens:
        subprocess.run(
            ["node", "frontend/demo/capture.mjs"],
            cwd=ROOT,
            check=True,
            env={**os.environ, "DEMO_URL": (OUT / "demo/index.html").as_uri()},
        )
    source = ROOT / "guide"
    dest = OUT / "guide"
    dest.mkdir(exist_ok=True)
    pages = ("index.html", "slides.css", "slides.js", "home.css")
    shutil.copyfile(ROOT / "LICENSE", OUT / "LICENSE.txt")
    files = [
        OUT / "index.html",
        OUT / "LICENSE.txt",
        OUT / "demo/index.html",
        OUT / "demo/THIRD-PARTY-NOTICES.txt",
    ]
    files.extend((OUT / "demo/assets").glob("*.js"))
    for name in pages:
        files.append(dest / name)
        shutil.copyfile(source / name, dest / name)
    assets = dest / "assets"
    assets.mkdir(exist_ok=True)
    for asset in (source / "assets").iterdir():
        if asset.suffix in {".svg", ".png"} and not asset.is_symlink():
            shutil.copyfile(asset, assets / asset.name)
            files.append(assets / asset.name)
    shutil.copyfile(source / "home.html", OUT / "index.html")
    if args.web_only:
        # The web-only build must not point at an old or missing PDF.
        for page in (OUT / "index.html", dest / "index.html"):
            original = page.read_text(encoding="utf-8")
            html, count = re.subn(
                r'<a\s+class="(?:pdf|download)"[^>]*>.*?</a\s*>',
                "",
                original,
                flags=re.DOTALL,
            )
            if count != 1 or html.count("<section") != original.count("<section"):
                raise ValueError(f"Unexpected PDF link in {page.name}")
            page.write_text(html, encoding="utf-8")
    else:
        subprocess.run(["node", "scripts/check_showcase.mjs"], cwd=ROOT, check=True)
        files.append(OUT / "HR-AgentOS.pdf")
        archive = ROOT / ".local-preview/HR-AgentOS-preview.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            for path in sorted(files):
                if path.resolve() != path or not path.is_file():
                    raise ValueError(f"Invalid preview asset {path.name}")
                bundle.write(path, "HR-AgentOS/" + path.relative_to(OUT).as_posix())
        print(archive)
    print(OUT / "index.html")


if __name__ == "__main__":
    build()
