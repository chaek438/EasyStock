"""Exercise the new user flows against a disposable database in Chromium."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image

from smoke_mvp import ROOT, Server


def main():
    with TemporaryDirectory(prefix='easystock-phase2-') as directory:
        temp = Path(directory)
        Image.new('RGB', (200, 150), '#2a8260').save(temp / 'front.png')
        Image.new('RGB', (200, 150), '#3463a5').save(temp / 'back.png')
        with (temp / 'server.log').open('w', encoding='utf-8') as log:
            server = Server(temp / 'demo.db', log)
            try:
                server.start()
                result = subprocess.run(['node', str(ROOT / 'tests' / 'phase2-e2e.mjs')], cwd=ROOT,
                                        env=dict(os.environ, EASYSTOCK_URL=server.base,
                                                 EASYSTOCK_TEST_PHOTOS=str(temp)), timeout=90)
                return result.returncode
            finally:
                server.stop()


if __name__ == '__main__':
    raise SystemExit(main())
