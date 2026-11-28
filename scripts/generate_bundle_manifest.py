"""Generate bundle-manifest.json matching fast-quick-cut-web local-model-manager schema."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dir', required=True, type=Path)
    parser.add_argument('--backend', required=True, choices=('cpu', 'cuda12'))
    parser.add_argument('--version', default='1.0.0')
    args = parser.parse_args()

    root = args.dir.resolve()
    if not (root / 'wemm-native.exe').is_file():
        raise SystemExit(f"Missing wemm-native.exe in {root}")

    files = []
    total_bytes = 0
    for item in sorted(root.iterdir(), key=lambda p: p.name):
        if not item.is_file():
            continue
        if item.name in ('bundle-manifest.json', '.verified.json'):
            continue
        size = item.stat().st_size
        files.append({
            'name': item.name,
            'size': size,
            'sha256': sha256_file(item),
        })
        total_bytes += size

    manifest = {
        'schemaVersion': 1,
        'kind': 'runtime',
        'backend': args.backend,
        'version': args.version,
        'minVramMB': 0,
        'totalBytes': total_bytes,
        'generatedAt': datetime.datetime.now(datetime.timezone.utc).isoformat().replace('+00:00', 'Z'),
        'files': files,
    }

    out = root / 'bundle-manifest.json'
    out.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f"Generated {out} ({len(files)} files, {total_bytes} bytes)")


if __name__ == '__main__':
    main()
