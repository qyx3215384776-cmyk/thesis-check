"""文本规范化：繁转简（逐字、长度不变）、去空白、全角标点转半角。

规范化必须是「逐字映射」，这样规范化文本里的每个位置都能对应回 PDF 上的一个原始字符，
从而把正则匹配到的区间换算成高亮框。
"""
import json
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "t2s.json"), encoding="utf-8") as f:
    _T2S = json.load(f)

_PUNCT = {
    "（": "(", "）": ")", "，": ",", "：": ":", "％": "%", "－": "-", "╱": "/",
    "；": ";", "　": " ", "＋": "+", "．": ".", "﹣": "-", "−": "-",
}
_T2S.update(_PUNCT)

WS = set(" \t\r\n 　​")


def norm_char(c: str) -> str:
    return _T2S.get(c, c)


def to_simplified(s: str) -> str:
    """整段繁转简（逐字），保留空白。用于展示或关键词匹配。"""
    return "".join(_T2S.get(c, c) for c in s)


def normalize(s: str) -> str:
    """规范化：繁转简 + 去空白 + 标点半角。"""
    return "".join(_T2S.get(c, c) for c in s if c not in WS)


NUM = r"-?\(?[\d,]+(?:\.\d+)?\)?"


def parse_num(s):
    """把 '1,234.5' '(273,816,572)' '-4.12%' 解析成 float；失败返回 None。"""
    if s is None:
        return None
    s = s.strip().replace(",", "").replace("%", "")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


_NUM_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str):
    """抽出文本中的全部数字（去千分位），用于「模型不得引入原文没有的数字」校验。"""
    out = set()
    for m in _NUM_TOKEN.finditer(text or ""):
        tok = m.group(0).replace(",", "")
        out.add(tok)
        if "." in tok:
            out.add(tok.rstrip("0").rstrip("."))
    return out
