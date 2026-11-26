"""模拟聊天文本修正：繁体转简体、常见 OCR 错字、标点与空格整理。

分两档：
- normalize_text(): 纯规则，快、可全量跑，只做高置信度的替换
- 明显乱码的行（整句没有可读词）规则修不了，交给 AI 那档

规则库只放「一对一且不会误伤」的替换，宁可少改也不要把正确的句子改坏。
"""

from __future__ import annotations

import re

try:  # 繁体转简体
    import opencc

    _CC = opencc.OpenCC("t2s")
except Exception:  # noqa: BLE001
    _CC = None


# 高置信度 OCR 错字（左 -> 右）。按「出现的上下文一定错」的原则收录。
TYPO_MAP = {
    "鲎得": "觉得",
    "开囗": "开口",
    "汀西": "江西",
    "首牲": "首冲",
    "三吧": "三把",
    "說得硬打": "说得硬打",
    "耶个": "那个",
    "舊候": "时候",
    "时候你识": "时候你试",
    "绐": "给",
    "堆护": "维护",
    "尽的去": "尽量去",
    "心倩": "心情",
    "即郁": "抑郁",
    "幫": "帮",
    "讓": "让",
}


def to_simplified(text: str) -> str:
    if _CC is None or not text:
        return text
    try:
        return _CC.convert(text)
    except Exception:  # noqa: BLE001
        return text


def clean_punct(text: str) -> str:
    s = text
    s = s.replace("．", "。").replace("﹒", "。").replace("丨", "|")
    # 中文之间夹着的孤立 0（OCR 残留，例如「没 0 的」）
    s = re.sub(r"(?<=[\u4e00-\u9fa5，。！？、])\s*0\s*(?=[\u4e00-\u9fa5，。！？、])", "", s)
    # 中文之间的多余空格（OCR 常见）
    s = re.sub(r"(?<=[\u4e00-\u9fa5，。！？、])\s+(?=[\u4e00-\u9fa5，。！？、])", "", s)
    # 标点前的空格 / 标点后的重复空格
    s = re.sub(r"\s+([，。！？、：；])", r"\1", s)
    s = re.sub(r"([，。！？、：；])\s{2,}", r"\1", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def normalize_text(text: str) -> str:
    original = str(text or "")
    if not original.strip():
        return original
    fixed = to_simplified(original)
    for wrong, right in TYPO_MAP.items():
        if wrong in fixed:
            fixed = fixed.replace(wrong, right)
    fixed = clean_punct(fixed)
    return fixed


def looks_garbled(text: str) -> bool:
    """粗判：整句没有常见词、或汉字与符号比例异常，就当成需要 AI 修的乱码。"""
    s = str(text or "").strip()
    if not s:
        return False
    han = len(re.findall(r"[\u4e00-\u9fa5]", s))
    if han < 3:
        return False
    # 拉丁字母/数字/符号过多
    weird = len(re.findall(r"[^\u4e00-\u9fa5\u3000-\u303f，。！？、：；a-zA-Z0-9\s]", s))
    if weird / max(1, len(s)) > 0.15:
        return True
    # 罕见字比例（这些字在正常口语里几乎不出现）
    rare = len(re.findall(r"[厶尢巪鴟跽菅黽聿坝罹丬嚥嫑甭叵仝奕鲎垡齷牲悖昷页迥汩習刈輒傖羆瞘雛堊鹺軋該準嗎賺軌貝捲迴軍罰巔]", s))
    return rare >= 2
