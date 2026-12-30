"""Validate public Web assets and remove links to private development documents."""
import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import re
import zipfile

PUBLIC_SUFFIXES = {'.html', '.js', '.css', '.json', '.png', '.webp', '.svg',
                   '.wasm', '.pck', '.txt', '.ico', '.jpg', '.woff', '.woff2'}


class GuidePlates(HTMLParser):
    """Allow only locally referenced, directly included illustrated guide files."""
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        if tag != 'img':
            return
        for key, value in attrs:
            if key in {'src', 'data-plate', 'data-still', 'data-animated'} and value and value.startswith('guide-art/'):
                if not re.fullmatch(r'guide-art/[a-zA-Z0-9_-]+\.(?:png|webp)', value):
                    raise ValueError('Invalid guide image reference: ' + value)
                self.paths.add(value)


def _guide_images(bundle):
    plates = GuidePlates()
    if 'guide.html' in bundle.namelist():
        guide = bundle.read('guide.html')
        if b'guide-art/' in guide:
            plates.feed(guide.decode('utf-8'))
            plates.close()
    return plates.paths


def _check_plate(bundle, info, expected):
    name = info.filename
    if name not in expected:
        raise ValueError('Unexpected guide file: ' + name)
    with bundle.open(info) as resource:
        header = resource.read(16)
    if name.endswith('.png'):
        valid = header == b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
    else:
        valid = (header[:4] == b'RIFF' and header[8:12] == b'WEBP' and
                 int.from_bytes(header[4:8], 'little') + 8 == info.file_size)
    if not valid:
        raise ValueError('Unexpected guide image format: ' + name)
    expected.remove(name)


def audit_archive(archive):
    with zipfile.ZipFile(archive) as bundle:
        expected = _guide_images(bundle)
        for info in bundle.infolist():
            path = PurePosixPath(info.filename)
            if (path.is_absolute() or '..' in path.parts or '\\' in info.filename
                    or any(part.startswith('.') for part in path.parts)
                    or (info.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('Unsafe public archive path: ' + info.filename)
            if path.parts[:1] == ('guide-art',):
                if info.filename != 'guide-art/':
                    _check_plate(bundle, info, expected)
                continue
            # Only exported runtime files and the published reader/preview belong here.
            if len(path.parts) > 1 and path.parts[0] not in {'spec', 'social'}:
                raise ValueError('Not a public runtime directory: ' + info.filename)
            if not info.is_dir() and path.suffix.lower() not in PUBLIC_SUFFIXES:
                raise ValueError('Source or unsupported file in public archive: ' + info.filename)
        if expected:
            raise ValueError('Missing guide images: ' + ', '.join(sorted(expected)))


def sanitize_site(site):
    # Historic releases retain their original ZIP/checksum. Only the served reader
    # loses internal source links; game bytes and published design claims stay intact.
    for spec in (site / 'spec', site / 'main/spec'):
        page = spec / 'index.html'
        if not page.exists():
            continue
        html = page.read_text()
        html = re.sub(r'<details class="sources">.*?</details>', '', html, flags=re.S)
        html = re.sub(r'<a\b[^>]*href="https://github\.com/Poyueh/cyber-kingdom(?:-demo)?/(?:blob|tree)/[^"]*"[^>]*>.*?</a>', '', html, flags=re.S)
        page.write_text(html)
        manifest_path = spec / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        for name in manifest['files']:
            path = (spec / name).resolve()
            if not path.is_relative_to(spec.resolve()):
                raise ValueError('Unsafe specification manifest path')
            manifest['files'][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', type=Path, required=True)
    parser.add_argument('--site', type=Path)
    args = parser.parse_args()
    for archive in args.release.glob('*Web-*.zip'):
        audit_archive(archive)
    if args.site:
        sanitize_site(args.site)
