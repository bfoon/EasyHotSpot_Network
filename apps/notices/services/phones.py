import re


def number(text, country="220"):
    """"300 12 34", "00220 3001234", "+220-300-1234" → "+2203001234"; "" when it is no phone number."""
    t = re.sub(r"[\s().\-/]", "", text or "")
    if t.startswith("00"):
        t = "+" + t[2:]
    if not re.fullmatch(r"\+?\d{5,15}", t):
        return ""
    if t.startswith("+"):
        return t if 8 <= len(t) <= 16 else ""
    code = re.sub(r"\D", "", country or "")
    # already with its country code, only the + is missing
    if code and t.startswith(code) and len(t) >= len(code) + 7:
        return "+" + t
    t = t.lstrip("0")
    return f"+{code}{t}" if code and len(code + t) >= 8 else ""
