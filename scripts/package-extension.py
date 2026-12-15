"""Build a dependency-free load-unpacked Chrome extension ZIP; never include local state."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import json

root = Path(__file__).resolve().parents[1]
source = root / 'chrome-extension'
manifest = json.loads((source / 'manifest.json').read_text())
assert manifest['manifest_version'] == 3
files = ['manifest.json', 'background.js', 'content.js', 'core.js', 'client.js',
         'panel.html', 'panel.css', 'panel.js', 'README.md']
destination = root / 'dist' / 'acadence-chrome-extension.zip'
destination.parent.mkdir(exist_ok=True)
with ZipFile(destination, 'w', ZIP_DEFLATED) as archive:
    for name in files:
        archive.write(source / name, name)
print(destination)
