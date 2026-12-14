#!/usr/bin/env python3
"""Stage the extension and pack it into dist/waiting-on-you-<version>.vsix (a .vsix is a zip file).

  python scripts/build_vsix.py           stage, then pack with Python's zipfile (no Node needed)
  python scripts/build_vsix.py --stage   only stage (CI then packs with `vsce package`)

Staging copies into vscode/ what the extension ships but the repo keeps once: the Python core
(src/waiting_on_you.py -> vscode/python/), LICENSE and CHANGELOG.md. It also checks that the
three version numbers agree.
"""
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "vscode"
SHIP = ["package.json", "extension.js", "model.js", "README.md", "CHANGELOG.md", "LICENSE",
        "media/icon.png", "media/activity.svg", "python/waiting_on_you.py"]
TYPES = {".vsixmanifest": "text/xml", ".json": "application/json", ".js": "application/javascript",
         ".svg": "image/svg+xml", ".md": "text/markdown", ".png": "image/png", ".py": "text/x-python",
         ".txt": "text/plain"}


def stage() -> dict:
    pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
    core = (ROOT / "src" / "waiting_on_you.py").read_text(encoding="utf-8")
    py_version = re.search(r'^__version__ = "([^"]+)"', core, re.M).group(1)
    toml_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if pkg["version"] != py_version:
        raise SystemExit(f"version mismatch: vscode/package.json {pkg['version']} vs src/waiting_on_you.py {py_version}")
    if 'dynamic = ["version"]' not in toml_text:
        raise SystemExit("pyproject.toml should take its version from waiting_on_you.__version__")
    (EXT / "python").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "src" / "waiting_on_you.py", EXT / "python" / "waiting_on_you.py")
    shutil.copyfile(ROOT / "LICENSE", EXT / "LICENSE")
    shutil.copyfile(ROOT / "CHANGELOG.md", EXT / "CHANGELOG.md")
    return pkg


def pack(pkg: dict) -> Path:
    files = [EXT / f for f in SHIP]
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise SystemExit(f"missing: {missing}")
    # in the zip, LICENSE becomes LICENSE.txt (as vsce does), so every file has an extension
    names = {f: "extension/" + f.relative_to(EXT).as_posix() + (".txt" if not f.suffix else "") for f in files}
    exts = sorted({".vsixmanifest"} | {Path(n).suffix.lower() for n in names.values()})
    content_types = ('<?xml version="1.0" encoding="utf-8"?>\n'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     + "".join(f'<Default Extension="{e}" ContentType="{TYPES[e]}"/>' for e in exts)
                     + "</Types>\n")
    tags = ",".join(pkg.get("keywords", []))
    manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="{escape(pkg['name'])}" Version="{escape(pkg['version'])}" Publisher="{escape(pkg['publisher'])}" />
    <DisplayName>{escape(pkg['displayName'])}</DisplayName>
    <Description xml:space="preserve">{escape(pkg['description'])}</Description>
    <Tags>{escape(tags)}</Tags>
    <Categories>{escape(','.join(pkg.get('categories', ['Other'])))}</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{escape(pkg['engines']['vscode'])}" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="{escape(','.join(pkg.get('extensionKind', ['workspace'])))}" />
      <Property Id="Microsoft.VisualStudio.Code.LocalizedLanguages" Value="" />
      <Property Id="Microsoft.VisualStudio.Services.Links.Source" Value="{escape(pkg['repository']['url'])}" />
      <Property Id="Microsoft.VisualStudio.Services.Links.Support" Value="{escape(pkg['bugs']['url'])}" />
      <Property Id="Microsoft.VisualStudio.Services.Branding.Color" Value="{escape(pkg['galleryBanner']['color'])}" />
      <Property Id="Microsoft.VisualStudio.Services.Branding.Theme" Value="{escape(pkg['galleryBanner']['theme'])}" />
    </Properties>
    <License>extension/LICENSE.txt</License>
    <Icon>extension/media/icon.png</Icon>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Changelog" Path="extension/CHANGELOG.md" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/LICENSE.txt" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Icons.Default" Path="extension/media/icon.png" Addressable="true" />
  </Assets>
</PackageManifest>
"""
    out = ROOT / "dist" / f"{pkg['name']}-{pkg['version']}.vsix"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("extension.vsixmanifest", manifest)
        for f in files:
            z.write(f, names[f])
    return out


def main() -> int:
    pkg = stage()
    if "--stage" in sys.argv:
        print(f"staged vscode/ for version {pkg['version']}")
        return 0
    out = pack(pkg)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
