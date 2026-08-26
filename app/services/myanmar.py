from __future__ import annotations

import unicodedata

from myanmartools import ZawgyiDetector

_detector = ZawgyiDetector()


def normalize_text(value: str) -> str:
    """Store Myanmar input as NFC Unicode, converting confident Zawgyi paragraphs."""
    text = unicodedata.normalize("NFC", str(value or ""))
    output = []
    for paragraph in text.splitlines(keepends=True):
        sample = paragraph.strip()
        myanmar_chars = sum("\u1000" <= char <= "\u109f" for char in sample)
        if len(sample) >= 20 and myanmar_chars >= 4:
            try:
                probability = _detector.get_zawgyi_probability(sample)
                if probability >= 0.8:
                    from burmese_tools import tools
                    paragraph = tools.zaw2uni(paragraph)
            except Exception:
                pass
        output.append(paragraph)
    return unicodedata.normalize("NFC", "".join(output))


def syllable_breaks(value: str) -> str:
    text = normalize_text(value)
    try:
        from burmese_tools import tools
        return "\u200b".join(tools.uni_syllable(text, type=1))
    except Exception:
        return text
