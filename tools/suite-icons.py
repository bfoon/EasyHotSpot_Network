"""Draws the icons of the office apps: one family, two sheets of paper on a coloured tile. Writes them for the box and for the
desktop app (EHS Business Apps), so both look the same.   python3 tools/suite-icons.py"""
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent
W, D, D3 = 'fill="#fff"', *(f'fill="none" stroke="#fff" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"' for w in (3.4, 3))


def ink(c, w=3):                                    # lines on white paper, in the app's own colour
    return f'fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"'


def paper(x=19, y=13, w=26, h=38, fold=9):
    return (f'<path d="M{x + 4} {y}h{w - fold - 4}l{fold} {fold}v{h - fold - 4}a4 4 0 0 1-4 4h-{w - 8}a4 4 0 0 1-4-4v-{h - 8}a4 4 0 0 1 4-4z" {W}/>'
            f'<path d="M{x + w - fold} {y}l{fold} {fold}h-{fold - 2.5}a2.5 2.5 0 0 1-2.5-2.5z" fill="#000" opacity=".16"/>')


ICONS = {   # key: light, dark, what stands on the tile (c = the dark colour)
    "home": ("#34c98a", "#0b7a4b", lambda c: f'<rect x="15" y="15" width="15" height="15" rx="4.5" {W}/><rect x="34" y="15" width="15" height="15" rx="4.5" {W} opacity=".72"/><rect x="15" y="34" width="15" height="15" rx="4.5" {W} opacity=".72"/><circle cx="41.5" cy="41.5" r="7.5" {W}/>'),
    "files": ("#ffc75a", "#e08a00", lambda c: f'<path d="M12 22a4 4 0 0 1 4-4h10l5 5h17a4 4 0 0 1 4 4v3H12z" {W} opacity=".62"/><path d="M12 28h40v16a4 4 0 0 1-4 4H16a4 4 0 0 1-4-4z" {W}/><path d="M27 41h10" {ink(c)}/>'),
    "docs": ("#5b9dff", "#1d5fd0", lambda c: paper() + f'<path d="M25 30h14M25 36.5h14M25 43h8" {ink(c)}/>'),
    "sheets": ("#4ccf8f", "#0c8a55", lambda c: f'<rect x="14" y="16" width="36" height="32" rx="5" {W}/><path d="M14 26.500h36M14 37h36M26 16v32M38 26.500V48" {ink(c, 2.6)}/>'),
    "slides": ("#ffab5e", "#e0650b", lambda c: f'<rect x="12" y="15" width="40" height="27" rx="4.500" {W}/><path d="M32 42v5M24 50l8-4 8 4" {D}/><path d="M22 34v-5M29 34v-9M36 34v-6M43 34V22" {ink(c)}/>'),
    "studio": ("#ff7fc0", "#c2187a", lambda c: f'<path d="M32 13c-11 0-19.500 8-19.500 18.500S20.500 51 30 51c4 0 4.600-3 3.200-5.400-1.700-3 .3-6 3.800-6h5.500c5.500 0 9-3.800 9-9C51.500 20.500 43 13 32 13z" {W}/><circle cx="22.500" cy="31" r="3.200" fill="{c}"/><circle cx="28" cy="22.500" r="3.200" fill="{c}" opacity=".7"/><circle cx="37.500" cy="22" r="3.200" fill="{c}" opacity=".45"/><circle cx="44" cy="29.500" r="3" fill="{c}" opacity=".85"/>'),
    "planner": ("#9b8cff", "#5b3fd6", lambda c: f'<rect x="13" y="15" width="11" height="34" rx="3.500" {W}/><rect x="26.500" y="15" width="11" height="22" rx="3.500" {W} opacity=".8"/><rect x="40" y="15" width="11" height="28" rx="3.500" {W} opacity=".62"/><path d="M16.500 22h4M16.500 28h4M30 22h4M43.500 22h4" {ink(c, 2.4)}/>'),
    "meetings": ("#b3cf4a", "#56750c", lambda c: f'<rect x="15" y="12" width="34" height="40" rx="5" {W}/><path d="M22.500 12v40" stroke="{c}" stroke-opacity=".3" stroke-width="2"/><rect x="26" y="17" width="6.500" height="6" rx="1.800" fill="{c}"/><rect x="34" y="17" width="4" height="6" rx="1.800" fill="{c}" opacity=".5"/><rect x="39.500" y="17" width="5.500" height="6" rx="1.800" fill="{c}" opacity=".75"/><path d="M27.500 31H44M27.500 37.500h11M27.500 44H44" {ink(c, 2.8)}/>'),
    "forms": ("#45cfe3", "#0782a0", lambda c: paper() + f'<path d="M24.500 30l2 2 3.500-4M24.500 40l2 2 3.500-4M34 30.500h5M34 40.500h5" {ink(c, 2.7)}/>'),
    "chat": ("#5cb4ff", "#2069dc", lambda c: f'<path d="M17 15h23a5 5 0 0 1 5 5v13a5 5 0 0 1-5 5H26l-8 7v-7h-1a5 5 0 0 1-5-5V20a5 5 0 0 1 5-5z" {W}/><path d="M48.500 25.500A4.500 4.500 0 0 1 52 30v11a4.500 4.500 0 0 1-4.500 4.500V51l-6.500-5.500h-9" {D3} opacity=".75"/><circle cx="21.500" cy="26.500" r="2.400" fill="{c}"/><circle cx="28.500" cy="26.500" r="2.400" fill="{c}"/><circle cx="35.500" cy="26.500" r="2.400" fill="{c}"/>'),
    "sign": ("#ff8f6b", "#c23a1a", lambda c: f'<path d="M37.500 14.500l9 9L29 41l-11.500 2.500L20 32z" {W}/><path d="M33.500 18.500l9 9" {ink(c, 2.4)}/><path d="M14 50c5-5 7 2 11.500-1s6-3 8 0 6 1.500 14.500-1" {D}/>'),
    "flows": ("#3fd0bd", "#0b7f74", lambda c: f'<circle cx="19" cy="20" r="6.500" {W}/><rect x="39" y="25.500" width="13" height="13" rx="4" {W}/><circle cx="19" cy="45" r="6.500" {W} opacity=".7"/><path d="M25.500 20H31a4 4 0 0 1 4 4v4a4 4 0 0 0 4 4M25.500 45H31a4 4 0 0 0 4-4v-5" {D3}/>'),
    "pdf": ("#ff7b7b", "#c81e2c", lambda c: paper() + f'<path d="M26 43c5-3 7.500-12 6-14.500-1.400-2.300-3.300.6-1.800 4.300C32 37 36 39.500 39 39" {ink(c, 2.8)}/>'),
    "till": ("#ffb648", "#d06a00", lambda c: f'<rect x="21" y="12" width="22" height="13" rx="3.500" {W} opacity=".72"/><path d="M18 27h28l5 14.500V46a4 4 0 0 1-4 4H17a4 4 0 0 1-4-4v-4.500z" {W}/><path d="M22.500 33h2M31 33h2M39.500 33h2M21 38.500h2M31 38.500h2M41 38.500h2" {ink(c)}/>'),
    "shop": ("#ff9d6e", "#d9480f", lambda c: f'<path d="M17 30v16a4 4 0 0 0 4 4h22a4 4 0 0 0 4-4V30z" {W} opacity=".75"/><path d="M16 14h32l4 11a6 6 0 0 1-10 4 6.500 6.500 0 0 1-10 0 6.500 6.500 0 0 1-10 0 6 6 0 0 1-10-4z" {W}/><path d="M28 50V40a4 4 0 0 1 8 0v10" fill="{c}" opacity=".85"/>'),
    "business": ("#4fb8a8", "#0a6b5f", lambda c: f'<path d="M25 20v-3a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v3" {D}/><rect x="12" y="20" width="40" height="29" rx="5" {W}/><path d="M12 33.500h15M37 33.500h15" {ink(c, 2.6)}/><rect x="27.500" y="30" width="9" height="7.500" rx="2.500" fill="{c}"/>'),
    "payslips": ("#7fb98f", "#2f6f4f", lambda c: f'<path d="M18 13h28v37l-4.700-3.500L36.700 50 32 46.500 27.300 50l-4.600-3.500L18 50z" {W}/><circle cx="32" cy="24.500" r="4.800" fill="{c}"/><path d="M25 35h14M25 40.500h9" {ink(c, 2.7)}/>'),
    "vouchers": ("#f3cd4e", "#b07d00", lambda c: f'<path d="M12 23a4 4 0 0 1 4-4h32a4 4 0 0 1 4 4v4.500a4.500 4.500 0 0 0 0 9V41a4 4 0 0 1-4 4H16a4 4 0 0 1-4-4v-4.500a4.500 4.500 0 0 0 0-9z" {W}/><path d="M39 23.500v2M39 31v2M39 38.500v2" {ink(c)}/><path d="M20 28.500h12M20 35.500h8" {ink(c)}/>'),
    "qr": ("#7c8ba3", "#2f3b52", lambda c: f'<path d="M15 15h14v14H15zM35 15h14v14H35zM15 35h14v14H15z" {W} stroke="#fff" stroke-width="2" stroke-linejoin="round"/><path d="M20 20h4v4h-4zM40 20h4v4h-4zM20 40h4v4h-4z" fill="{c}"/><path d="M35 35h5v5h-5zM44 35h5v5h-5zM35 44h5v5h-5zM42 42h7v7h-7z" {W}/>'),
    "tools": ("#93a3b8", "#475569", lambda c: f'<path d="M45.500 14.500a10.500 10.500 0 0 0-13 13.500L15 45.500a4.200 4.200 0 0 0 0 5l.500.500a4.200 4.200 0 0 0 5 0L38 33.500a10.500 10.500 0 0 0 13.500-13l-6.500 6.500-6-1.500-1.500-6z" {W}/><circle cx="19.500" cy="46.500" r="2.200" fill="{c}"/>'),
    "knock": ("#4ade9e", "#047857", lambda c: f'<rect x="24" y="22" width="16" height="28" rx="4" {W}/><path d="M29.500 45h5" {ink(c, 2.4)}/><path d="M18.500 38a15 15 0 0 1 0-19M13 42.500a23 23 0 0 1 0-28M45.500 38a15 15 0 0 0 0-19M51 42.500a23 23 0 0 0 0-28" {D3}/>'),
    "storage": ("#8b93ff", "#4338ca", lambda c: f'<path d="M30 14v18l12.700 12.700A18 18 0 1 1 30 14z" {W}/><path d="M35 13a18 18 0 0 1 16 16H35z" {W} opacity=".7"/><path d="M36 34h15a18 18 0 0 1-4.500 10z" {W} opacity=".45"/>'),
    "file": ("#a7b4c5", "#5b6b80", lambda c: paper() + f'<path d="M25 33h14M25 40h9" {ink(c)}/>'),
    "image": ("#7dd3c0", "#0f766e", lambda c: f'<rect x="12" y="15" width="40" height="34" rx="6" {W}/><circle cx="23" cy="26" r="4" fill="{c}" opacity=".6"/><path d="M12 43l10.500-10 8 7.500 9-10.500L52 42v1a6 6 0 0 1-6 6H18a6 6 0 0 1-6-6z" fill="{c}" opacity=".85"/>'),
    "video": ("#a78bfa", "#6d28d9", lambda c: f'<rect x="12" y="16" width="40" height="32" rx="7" {W}/><path d="M28 25.500v13l11-6.500z" fill="{c}"/>'),
}


def draw(key):
    a, b, f = ICONS[key]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2=".7" y2="1"><stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient></defs>'
            f'<rect width="64" height="64" rx="16" fill="url(#g)"/><path d="M0 16A16 16 0 0 1 16 0h32a16 16 0 0 1 16 16v6C44 12 20 14 0 30z" fill="#fff" opacity=".13"/>{f(b)}</svg>\n')


if __name__ == "__main__":
    for d in (TOP / "static/suite/icons", TOP / "desktop/ehs-business/renderer/icons"):
        d.mkdir(parents=True, exist_ok=True)
        for k in ICONS:
            (d / f"{k}.svg").write_text(draw(k))
    print(len(ICONS), "icons")
