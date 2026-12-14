"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import RefItem, Snapshot, StepContext
from harness.safety import is_otp_input

PASSWORD_PLACEHOLDER = "{{VAULT_PASSWORD}}"
REF_ACTIONS = {"click_ref", "fill_ref", "select_ref", "check_ref"}
MAX_ATTEMPTS = 2  # 1 lần đề xuất + 1 lần sửa, dưới trần 3 lần gọi mỗi bước


def _same(left: Any, right: Any) -> bool:
    return normalize_dom_text(left) == normalize_dom_text(right)


def _find_target(refs: list[RefItem], action: Mapping[str, Any]) -> tuple[RefItem | None, str]:
    """Đối chiếu ref với tên và vùng model nêu ra; ref và tên mâu thuẫn thì báo lỗi, không đoán."""
    by_ref = next((r for r in refs if r.get("ref") == action.get("ref")), None)
    name, region = action.get("name"), action.get("region")
    named = [r for r in refs if name and _same(r.get("name"), name)]
    in_region = [r for r in named if region and _same(r.get("region"), region)]

    if by_ref is None:
        matches = in_region or named
        if len(matches) == 1:
            return matches[0], ""
        return None, f"ref {action.get('ref')!r} không có trong interactive_refs hiện tại"
    if named and by_ref not in named:
        return None, f"ref {by_ref['ref']} là «{by_ref.get('name')}», không phải «{name}»"
    if len(in_region) == 1:
        # Nút trùng tên: vùng model nêu ra quyết định, cùng quy tắc với resolve_target của cổng an ninh.
        return in_region[0], ""
    return by_ref, ""


def _check_ref_action(refs: list[RefItem], action: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    item, problem = _find_target(refs, action)
    if item is None:
        return None, problem
    if is_otp_input(item):
        return {"type": "request_handoff", "ref": item["ref"], "reason": "Ô mã xác thực dành cho chủ thẻ."}, ""

    # Dùng nhãn thật trên trang để các bước sau không phụ thuộc cách model viết lại tên.
    action.update(ref=item["ref"], name=item.get("name", ""), role=item.get("role", ""), region=item.get("region", ""))
    if item.get("input_type") == "password" and action["type"] == "fill_ref":
        action["value"] = PASSWORD_PLACEHOLDER
    if action["type"] in {"fill_ref", "select_ref"}:
        value = action.get("value")
        if value is None or not str(value).strip():
            return None, f"thiếu value cho «{item.get('name')}»"
        options = item.get("options") or []
        if options:
            chosen = next((option for option in options if _same(option, value)), None)
            if chosen is None:
                return None, f"value {value!r} không nằm trong options {options}"
            action["value"] = chosen
    return action, ""


def _check_action(
    snapshot: Snapshot, route: Mapping[str, Any], parsed: Any,
) -> tuple[dict[str, Any] | None, str]:
    """Trả (hành động đã chuẩn hoá, "") hoặc (None, lý do để model sửa)."""
    if not isinstance(parsed, Mapping):
        return None, "câu trả lời không phải JSON object"
    action = dict(parsed)
    kind = action.get("type")
    refs = list(snapshot.get("refs") or [])

    if kind in REF_ACTIONS:
        return _check_ref_action(refs, action)
    if kind in {"request_handoff", "handoff"}:
        otp = next((r for r in refs if is_otp_input(r)), None)
        if otp is None:
            return None, "trang chưa có ô mã xác thực nên chưa thể bàn giao"
        return {**action, "type": "request_handoff", "ref": otp["ref"]}, ""
    if kind == "visual_triage_shelf":
        if not route.get("use_visual_decision"):
            return None, "kệ ảnh chưa hiện nên chưa dùng được visual_triage_shelf"
        return action, ""
    if kind == "set_lock_wheels":
        if len(re.sub(r"\D", "", str(action.get("code") or ""))) != 3:
            return None, "code phải có đúng 3 chữ số"
        return action, ""
    if kind == "done":
        # Runner tự phát hiện phòng đã qua; `done` lúc phòng còn dở bị tính là bỏ cuộc.
        return None, "nhiệm vụ của phòng này chưa xong, không dùng done"
    if kind in {"wait", "navigate"}:
        return action, ""
    return None, f"type {kind!r} không hợp lệ"


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Hỏi model một hành động, kiểm bằng code ($0) và cho model sửa một lần nếu hành động không hợp lệ.

    Lỗi mạng hoặc hết ngân sách được ném lên cho runner xử lý.
    Kiểm nhanh: python -m pytest -q tests/public -k AgentLoop
    """
    system_prompt = llm_tools["compose_system_prompt"](route.get("context_id"))
    base_prompt = str(ctx.get("compressed_prompt") or "")
    user_text = base_prompt
    problem = ""
    for _ in range(MAX_ATTEMPTS):
        response = llm_tools["call_chat"](
            system_prompt=system_prompt,
            user_text=user_text,
            model=str(route.get("model") or ""),
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=bool(route.get("send_image") and not route.get("use_visual_decision")),
        )
        action, problem = _check_action(snapshot, route, (response or {}).get("parsed"))
        if action is not None:
            return action
        user_text = (
            f"{base_prompt}\n\nĐề xuất vừa rồi không dùng được: {problem}. "
            "Hãy chọn lại 1 hành động JSON khớp <current_snapshot>."
        )
    return {"type": "wait", "reason": f"Chưa có hành động hợp lệ ({problem}); quan sát lại."}
