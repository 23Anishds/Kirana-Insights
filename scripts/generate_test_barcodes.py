#!/usr/bin/env python3
"""Generate printable EAN-13 barcode labels for every product in the database.

Usage:
    python scripts/generate_test_barcodes.py

Writes static/barcode_labels.html (served at /static/barcode_labels.html).
Open that page in a browser and print it, or scan the codes straight off a
second screen. The codes are valid EAN-13 checksum-wise, using the India
GS1 prefix (890) so phone scanners can decode them.
"""
import html
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from db import init_db, get_all_products  # noqa: E402

# EAN-13 bit patterns
L = ["0001101", "0011001", "0010011", "0111101", "0100011",
     "0110001", "0101111", "0111011", "0110111", "0001011"]
G = ["0100111", "0110011", "0011011", "0100001", "0011101",
     "0111001", "0000101", "0010001", "0001001", "0010111"]
R = ["1110010", "1100110", "1101100", "1000010", "1011100",
     "1001110", "1010000", "1000100", "1001000", "1110100"]
PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
          "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def ean13_bits(code: str) -> str:
    """Encodes a 13-digit EAN code into 95 modules (1 = bar, 0 = space)."""
    if len(code) != 13 or not code.isdigit():
        raise ValueError(f"Not a 13-digit EAN code: {code!r}")
    first, left, right = int(code[0]), code[1:7], code[7:]
    bits = "101"
    for digit, kind in zip(left, PARITY[first]):
        bits += (L if kind == "L" else G)[int(digit)]
    bits += "01010"
    for digit in right:
        bits += R[int(digit)]
    return bits + "101"


def barcode_svg(code: str, module_width: int = 2, bar_height: int = 68) -> str:
    """Renders an EAN-13 barcode as an inline SVG with quiet zones."""
    bits = ean13_bits(code)
    quiet = 9
    total_modules = quiet * 2 + len(bits)
    width = total_modules * module_width
    height = bar_height + 20

    rects = []
    i = 0
    while i < len(bits):
        if bits[i] == "1":
            run = 1
            while i + run < len(bits) and bits[i + run] == "1":
                run += 1
            x = (quiet + i) * module_width
            rects.append(
                f'<rect x="{x}" y="0" width="{run * module_width}" height="{bar_height}" fill="#111"/>'
            )
            i += run
        else:
            i += 1

    return (
        f'<svg class="barcode" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="EAN-13 {code}" '
        f'xmlns="http://www.w3.org/2000/svg">'
        f'<rect width="{width}" height="{height}" fill="#fff"/>'
        + "".join(rects)
        + f'<text x="{width / 2}" y="{bar_height + 15}" text-anchor="middle" '
          f'font-family="monospace" font-size="12" letter-spacing="2" fill="#111">{code}</text>'
        "</svg>"
    )


def build_html(products) -> str:
    labels = []
    for p in products:
        code = p.get("barcode") or ""
        svg = barcode_svg(code) if code else "<p>No barcode</p>"
        labels.append(
            f"""
            <div class="label">
              <div class="name">{html.escape(p['name'])}</div>
              <div class="meta">{html.escape(p['product_id'])} &middot; {html.escape(p['category'])}</div>
              {svg}
            </div>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Kirana Insight - Test barcode labels</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 24px; background: #f3f6f5; color: #14201f; }}
  header {{ max-width: 900px; margin: 0 auto 18px; }}
  h1 {{ margin: 0 0 6px; font-size: 22px; }}
  p {{ margin: 0; color: #5c6b68; font-size: 13px; line-height: 1.5; }}
  .toolbar {{ margin-top: 14px; display: flex; gap: 10px; flex-wrap: wrap; }}
  button, .btn-link {{ display: inline-block; border: 0; border-radius: 9px; background: #0F766E; color: #fff; font-weight: 700; font-size: 13px; padding: 10px 16px; cursor: pointer; text-decoration: none; }}
  .btn-link {{ background: #115E59; }}
  .grid {{ max-width: 900px; margin: 20px auto 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }}
  .label {{ background: #fff; border: 1px solid #dbe4e2; border-radius: 10px; padding: 14px; text-align: center; break-inside: avoid; }}
  .name {{ font-weight: 800; font-size: 14px; margin-bottom: 2px; }}
  .meta {{ color: #6a7a77; font-size: 11px; font-weight: 600; margin-bottom: 10px; }}
  .barcode {{ max-width: 100%; height: auto; }}
  @media print {{
    body {{ background: #fff; padding: 0; }}
    header {{ display: none; }}
    .grid {{ margin: 0; gap: 8px; max-width: none; }}
    .label {{ border: 1px dashed #bbb; border-radius: 6px; }}
  }}
</style>
</head>
<body>
<header>
  <h1>Kirana Insight &mdash; test barcode labels</h1>
  <p>These are valid EAN-13 codes for the demo products. Print this page (or scan them from screen)
     and use the phone page at <code>/scan</code> to receive stock.</p>
  <div class="toolbar">
    <button onclick="window.print()">Print labels</button>
    <a class="btn-link" href="/scan">Open scanner page</a>
  </div>
</header>
<div class="grid">
{''.join(labels)}
</div>
</body>
</html>
"""


def main() -> None:
    init_db()
    products = get_all_products()
    missing = [p["product_id"] for p in products if not p.get("barcode")]
    if missing:
        print("WARNING: no barcode for:", ", ".join(missing))

    out_dir = os.path.join(ROOT, "static")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "barcode_labels.html")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(build_html(products))

    print(f"Wrote {out_path} ({len(products)} labels)")
    print("Open http://localhost:8000/static/barcode_labels.html")


if __name__ == "__main__":
    main()
