"""Linux backend helpers for NaiBox."""
from pathlib import Path
import struct


def extract_icon_png(ico_path, dest_path):
    """Extract an embedded PNG frame (closest to 64x64) from an ICO file."""
    ico = Path(ico_path)
    dest = Path(dest_path)
    if dest.is_file() and dest.stat().st_mtime >= ico.stat().st_mtime:
        return dest

    data = ico.read_bytes()
    if len(data) < 6:
        raise ValueError('Invalid ICO header')
    reserved, img_type, count = struct.unpack_from('<HHH', data, 0)
    if reserved != 0 or img_type != 1 or count == 0:
        raise ValueError('Unsupported ICO format')

    candidates = []
    for index in range(count):
        entry_offset = 6 + index * 16
        if entry_offset + 16 > len(data):
            break
        width, height, _, _, _, _, size, offset = struct.unpack_from('<BBBBHHII', data, entry_offset)
        if offset + size > len(data):
            continue
        frame = data[offset:offset + size]
        if frame.startswith(b'\x89PNG\r\n\x1a\n'):
            dim = width or 256
            candidates.append((dim, height or 256, frame))

    if not candidates:
        raise ValueError('No embedded PNG frame found in ICO')

    # Prefer 64x64, otherwise closest PNG <= 128px, otherwise smallest available >= 64px or largest.
    exact = [c for c in candidates if c[0] == 64]
    if exact:
        chosen = exact[0][2]
    else:
        under_128 = [c for c in candidates if c[0] <= 128]
        pool = under_128 if under_128 else candidates
        chosen = min(pool, key=lambda c: (abs(c[0] - 64), -c[0]))[2]

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.tmp')
    tmp.write_bytes(chosen)
    tmp.replace(dest)
    return dest
