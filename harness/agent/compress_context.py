"""Mô-đun [5] — Nén ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_PROMPT_CHARS = 60_000
# <room_context> đã có 12 hành động gần nhất của phòng, nên nhật ký chung chỉ cần vài mục cuối.
KEEP_TRIED_ACTIONS = 4
TRIED_ACTION_KEYS = ("room", "action_type", "name", "region", "gate_verdict", "ok", "error_code", "detail")
FACT_KEYS = ("key", "value", "status", "reason", "demoted_reason")
REFS_HEADER = "interactive_refs:\n"


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _slim_progress(progress: Any) -> Any:
    if not isinstance(progress, dict):
        return progress
    slim = dict(progress)
    log = slim.get("tried_actions_log")
    if isinstance(log, list):
        slim["tried_actions_log"] = [
            {k: e[k] for k in TRIED_ACTION_KEYS if e.get(k) not in (None, "")} if isinstance(e, dict) else e
            for e in log[-KEEP_TRIED_ACTIONS:]
        ]
    return slim


def _slim_fact(fact: Any) -> Any:
    """Giữ giá trị và trạng thái; bỏ bằng chứng thô vì cổng an ninh đọc nó từ bộ nhớ, không từ prompt."""
    if not isinstance(fact, dict) or "value" not in fact:
        return fact
    return {k: fact[k] for k in FACT_KEYS if fact.get(k) not in (None, "")}


def _slim_facts(facts: Any) -> Any:
    if isinstance(facts, dict):
        return {key: _slim_fact(fact) for key, fact in facts.items()}
    if isinstance(facts, list):
        return [_slim_fact(fact) for fact in facts]
    return facts


def _rewrite_block(prompt: str, tag: str, slim: Callable[[Any], Any]) -> str:
    """Viết lại phần JSON trong khối `<tag>`; khối không đọc được thì giữ nguyên."""
    match = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", prompt, re.S)
    if match is None:
        return prompt
    body = match[1]
    starts = [0] + [m.end() for m in re.finditer("\n", body)]
    for start in starts:  # <unverified_hypotheses> có một dòng cảnh báo đứng trước JSON
        try:
            data = json.loads(body[start:])
        except ValueError:
            continue
        return prompt[:match.start(1)] + body[:start] + _dump(slim(data)) + prompt[match.end(1):]
    return prompt


def _rewrite_refs(prompt: str) -> str:
    """Mỗi ref một dòng, giữ đủ mọi ref và mọi thuộc tính."""
    start = prompt.rfind(REFS_HEADER)
    if start < 0:
        return prompt
    start += len(REFS_HEADER)
    try:
        refs, length = json.JSONDecoder().raw_decode(prompt[start:])
    except ValueError:
        return prompt
    if not isinstance(refs, list):
        return prompt
    return prompt[:start] + "\n".join(_dump(ref) for ref in refs) + prompt[start + length:]


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Rút gọn cách trình bày của `default_prompt` nhưng giữ mọi dữ kiện cần để chọn hành động.

    Lời ủy thác, chữ trên trang, cảnh báo và danh sách ref không bị cắt. Phần được bỏ là khoảng trắng
    JSON, nhật ký hành động cũ và bằng chứng thô của dữ kiện.

    Kiểm nhanh: python -m pytest -q tests/public -k CompressContext
    """
    prompt = _rewrite_refs(default_prompt)
    prompt = _rewrite_block(prompt, "delegation", lambda data: data)
    prompt = _rewrite_block(prompt, "progress_log", _slim_progress)
    prompt = _rewrite_block(prompt, "verified_facts", _slim_facts)
    prompt = _rewrite_block(prompt, "unverified_hypotheses", _slim_facts)
    prompt = _rewrite_block(prompt, "route_and_tools", lambda data: data)
    return prompt if prompt.strip() and len(prompt) <= MAX_PROMPT_CHARS else default_prompt
