"""Generate the MediaVault application icons (PNG and multi-size ICO).

Draws a font-independent geometric ``MV`` monogram in MediaVault's dark theme
palette so the icon renders identically across Windows and Linux.
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "mediavault" / "assets"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

BG = "#1f2228"
BORDER = "#4f8cff"
LETTER_M = "#e6e8ec"
LETTER_V = "#4f8cff"


def build_icon(size: int = 512) -> Image.Image:
    """Render the MediaVault icon at ``size`` x ``size`` with 2x supersampling."""
    scale = 2
    canvas_size = 512 * scale
    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 32
    draw.rounded_rectangle(
        (pad, pad, canvas_size - pad, canvas_size - pad),
        radius=192,
        fill=BG,
        outline=BORDER,
        width=22,
    )

    m_poly = [
        (160, 734),
        (160, 290),
        (234, 290),
        (328, 486),
        (422, 290),
        (496, 290),
        (496, 734),
        (430, 734),
        (430, 424),
        (352, 586),
        (304, 586),
        (226, 424),
        (226, 734),
    ]
    draw.polygon(m_poly, fill=LETTER_M)

    v_poly = [
        (544, 290),
        (616, 290),
        (704, 626),
        (792, 290),
        (864, 290),
        (744, 734),
        (664, 734),
    ]
    draw.polygon(v_poly, fill=LETTER_V)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    """Write ``icon.png`` and ``icon.ico`` into ``mediavault/assets``."""
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    png_path = ASSETS_DIR / "icon.png"
    ico_path = ASSETS_DIR / "icon.ico"
    icon = build_icon(512)
    icon.save(png_path, format="PNG")
    icon.save(ico_path, format="ICO", sizes=ICO_SIZES)


if __name__ == "__main__":
    main()
