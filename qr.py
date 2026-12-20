"""
Minimal, pure-Python ISO/IEC 18004 QR Code generator (Versions 1-6, ECC Level L, Byte mode).
Zero external dependencies — renders both crisp terminal half-block art and inline SVG.
"""

from __future__ import annotations

# (version, size, data_codewords, ec_codewords, alignment_centers)
# All ECC Level L, single Reed-Solomon block for versions 1-5; version 6 uses 2 blocks.
_VERSIONS = [
    (1, 21, 19, 7, []),
    (2, 25, 34, 10, [6, 18]),
    (3, 29, 55, 15, [6, 22]),
    (4, 33, 80, 20, [6, 26]),
    (5, 37, 108, 26, [6, 30]),
]

# Precompute GF(256) exp/log tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator(ec_count)
    rem = list(data) + [0] * ec_count
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data) :]


def _format_bits(mask: int) -> int:
    # ECC Level L = 0b01
    data = (0b01 << 3) | mask
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _mask_fn(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty(grid: list[list[int]]) -> int:
    n = len(grid)
    score = 0
    # Rule 1: adjacent runs >= 5
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # Rule 4: balance
    dark = sum(sum(row) for row in grid)
    ratio = abs((dark * 100 // (n * n)) - 50) // 5
    score += ratio * 10
    return score


def make_qr_matrix(text: str) -> list[list[int]]:
    raw = text.encode("utf-8")
    selected = None
    for ver in _VERSIONS:
        # 4-bit mode + 8-bit length = 12 bits -> max bytes = data_cw - 2
        if len(raw) <= ver[2] - 2:
            selected = ver
            break
    if selected is None:
        raise ValueError("Text too long for compact QR encoder (max 106 bytes)")

    ver_num, size, data_cw, ec_cw, align_centers = selected

    # Build bit stream: Byte mode (0100) + 8-bit len + payload + terminator + padding
    bits: list[int] = []

    def push_bits(val: int, count: int) -> None:
        for i in range(count - 1, -1, -1):
            bits.append((val >> i) & 1)

    push_bits(0b0100, 4)
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)

    cap_bits = data_cw * 8
    term = min(4, cap_bits - len(bits))
    push_bits(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = [
        int("".join(str(b) for b in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad_cycle = [0xEC, 0x11]
    idx = 0
    while len(data_bytes) < data_cw:
        data_bytes.append(pad_cycle[idx % 2])
        idx += 1

    ec_bytes = _rs_encode(data_bytes, ec_cw)
    all_bytes = data_bytes + ec_bytes
    stream = [(byte >> i) & 1 for byte in all_bytes for i in range(7, -1, -1)]

    # Allocate grid and reserved function mask
    grid = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = top + r, left + c
                if 0 <= rr < size and 0 <= cc < size:
                    in_outer = 0 <= r <= 6 and 0 <= c <= 6
                    on_border = r in (0, 6) or c in (0, 6)
                    in_center = 2 <= r <= 4 and 2 <= c <= 4
                    val = 1 if (in_outer and (on_border or in_center)) else 0
                    set_func(rr, cc, val)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    for r in align_centers:
        for c in align_centers:
            if reserved[r][c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (max(abs(dr), abs(dc)) in (0, 2)) else 0
                    set_func(r + dr, c + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            set_func(6, i, val)
        if not reserved[i][6]:
            set_func(i, 6, val)

    # Dark module
    set_func(4 * ver_num + 9, 8, 1)

    # Reserve format info strips
    for i in range(9):
        reserved[8][i] = True
        reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
    for i in range(size - 7, size):
        reserved[i][8] = True

    # Place data bits in zig-zag order
    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    grid[r][c] = stream[bit_idx] if bit_idx < len(stream) else 0
                    bit_idx += 1
        col -= 2
        upward = not upward

    # Try all 8 masks and pick the lowest penalty
    best_grid = None
    best_score = 10**9
    for mask in range(8):
        cand = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_fn(mask, r, c):
                    cand[r][c] ^= 1
        # Write format info (MSB=bit 14 -> LSB=bit 0)
        fmt = _format_bits(mask)
        f_bits = [(fmt >> i) & 1 for i in range(14, -1, -1)]
        # Top-left copy
        tl_coords = [
            (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
        ]
        for (r, c), b in zip(tl_coords, f_bits):
            cand[r][c] = b
        # Split bottom-left & top-right copy
        bl_tr_coords = [
            (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
            (size - 5, 8), (size - 6, 8), (size - 7, 8),
            (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
            (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
        ]
        for (r, c), b in zip(bl_tr_coords, f_bits):
            cand[r][c] = b

        score = _penalty(cand)
        if score < best_score:
            best_score = score
            best_grid = cand

    return best_grid  # type: ignore[return-value]


def render_terminal_qr(text: str, border: int = 2) -> str:
    """Render compact, scannable QR code using Unicode half-blocks (dark-on-light inverted for dark terminals)."""
    matrix = make_qr_matrix(text)
    size = len(matrix)
    padded = (
        [[0] * (size + 2 * border) for _ in range(border)]
        + [[0] * border + row + [0] * border for row in matrix]
        + [[0] * (size + 2 * border) for _ in range(border)]
    )
    lines: list[str] = []
    # White background = light module (0), dark module = (1)
    # In dark terminals, drawing light modules as full white blocks (█) gives high contrast!
    for r in range(0, len(padded), 2):
        top = padded[r]
        bot = padded[r + 1] if r + 1 < len(padded) else [0] * len(top)
        row_chars = []
        for t, b in zip(top, bot):
            # t==0 means light (white), t==1 means dark (black)
            if t == 0 and b == 0:
                row_chars.append("\u2588")  # █ both light
            elif t == 0 and b == 1:
                row_chars.append("\u2580")  # ▀ top light, bottom dark
            elif t == 1 and b == 0:
                row_chars.append("\u2584")  # ▄ top dark, bottom light
            else:
                row_chars.append(" ")       # both dark
        lines.append("".join(row_chars))
    return "\n".join(lines)


def render_svg_qr(text: str, border: int = 3) -> str:
    """Render crisp vector SVG QR code."""
    matrix = make_qr_matrix(text)
    size = len(matrix)
    total = size + border * 2
    rects = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                rects.append(f'<rect x="{c + border}" y="{r + border}" width="1" height="1"/>')
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<g fill="#111114">{body}</g></svg>'
    )
