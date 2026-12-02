"""Resolve the Korean font shared by Pillow and the SDL backend."""
import os
from pathlib import Path


def resolve_font(font_path=None):
    configured = font_path or os.environ.get('TOKTOGI_FONT')
    candidates = (Path(configured),) if configured else (
        Path(__file__).with_name('fonts') / 'TerrarumSansBitmap.otf',
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(f'Bundled Terrarum Sans Bitmap font not found: {candidates}')
