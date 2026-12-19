"""Fetch selected licensed Wikimedia previews for GitHub source distributions."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

_MAX_BYTES = 1024 * 1024


def prepare_previews(directory, *, opener=urlopen):
    """Keep bundled files; download a missing pinned preview atomically."""
    manifest = json.loads((directory / 'public_previews.json').read_text(encoding='utf-8'))
    for sku, asset in manifest.items():
        if not sku.isascii() or not sku.replace('-', '').isalnum():
            raise ValueError('Invalid demo photo name')
        path = directory / (sku + '.jpg')
        if path.is_file():
            continue
        url = asset['url']
        host = urlsplit(url)
        if host.scheme != 'https' or host.netloc != 'thumb.wikimedia.org':
            raise ValueError('Unexpected demo image source')
        request = Request(url, headers={'User-Agent': 'EasyStock-demo/1.2.1'})
        with opener(request, timeout=6) as source:
            data = source.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or not data.startswith(b'\xff\xd8') or sha256(data).hexdigest() != asset['sha256']:
            raise ValueError(f'Unexpected demo preview: {sku}')
        tmp = None
        try:
            with NamedTemporaryFile(dir=directory, prefix='.demo-', suffix='.tmp', delete=False) as handle:
                tmp = Path(handle.name)
                handle.write(data)
            tmp.replace(path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
