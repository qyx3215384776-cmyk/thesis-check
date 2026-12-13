"""可选的大模型调用。

- 密钥只从环境变量读取：ANTHROPIC_API_KEY（Anthropic Messages API），
  或 LLM_API_KEY + LLM_BASE_URL（任意 OpenAI 兼容接口，例如国内模型服务）。
- 模型名：LLM_MODEL（可选）。
- 没有密钥时 available() 返回 False，调用方走规则方案，应用照常完整运行。
- 模型只用于「把自然语言逻辑拆成假设草稿」；核对、算术、结论都不经过模型。
- guard_numbers()：模型输出里出现、但输入原文里没有的数字，一律视为违规。
"""
import json
import os
import urllib.request

from .textnorm import numbers_in

ALLOWED_CONSTANTS = {"0", "1", "100"}


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or (os.environ.get("LLM_API_KEY") and os.environ.get("LLM_BASE_URL")))


def provider():
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("LLM_API_KEY") and os.environ.get("LLM_BASE_URL"):
        return "openai-compatible"
    return None


def complete(system, user, max_tokens=1500, timeout=60):
    p = provider()
    if p == "anthropic":
        body = {
            "model": os.environ.get("LLM_MODEL", "claude-sonnet-5-5"),
            "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", data=json.dumps(body).encode("utf-8"),
            headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                     "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    if p == "openai-compatible":
        base = os.environ["LLM_BASE_URL"].rstrip("/")
        body = {
            "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": 0,
        }
        req = urllib.request.Request(
            base + "/chat/completions", data=json.dumps(body).encode("utf-8"),
            headers={"authorization": "Bearer " + os.environ["LLM_API_KEY"], "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]
    raise RuntimeError("未配置大模型密钥")


def guard_numbers(output_text, source_text, extra_allowed=()):
    """返回模型输出中「原文没有」的数字列表（空列表 = 通过）。

    百分比在表达式里会写成小数（5% → 0.05），所以把原文里的百分数也换算成小数后加入白名单。
    """
    allowed = set(numbers_in(source_text)) | ALLOWED_CONSTANTS | set(extra_allowed)
    for n in list(allowed):
        try:
            v = float(n)
        except ValueError:
            continue
        for x in (v / 100, -v / 100, -v):
            allowed.add(f"{x:g}")
            allowed.add(str(round(x, 6)).rstrip("0").rstrip("."))
    bad = []
    for n in numbers_in(output_text):
        if n not in allowed and f"{float(n):g}" not in allowed:
            bad.append(n)
    return sorted(set(bad))
