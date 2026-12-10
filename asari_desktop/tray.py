"""Menu-bar (macOS) / system-tray (Windows) icon: the app's visible presence."""

import webbrowser


def make_icon(size=64):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(1, size // 32)
    d.ellipse((pad, pad, size - pad, size - pad), fill=(30, 94, 180, 255))
    try:
        font = ImageFont.load_default(size=int(size * 0.62))
    except TypeError:
        font = ImageFont.load_default()
    d.text((size / 2, size / 2), "a", fill="white", font=font, anchor="mm")
    return img


def create_tray(url: str, on_open_results, on_quit):
    """Returns a pystray Icon; call .run() on the main thread (required on macOS)."""
    import pystray

    def quit_(icon, _item):
        on_quit()

    menu = pystray.Menu(
        pystray.MenuItem("Open Asari Desktop", lambda *_: webbrowser.open(url), default=True),
        pystray.MenuItem("Open results folder", lambda *_: on_open_results()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_),
    )
    return pystray.Icon("asari-desktop", make_icon(), "Asari Desktop", menu)
