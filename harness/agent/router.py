"""Mô-đun [4] — Định tuyến model, cắt khối `SKILL.md` và bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Mapping

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, RefItem, Snapshot, StepContext

# Ba bậc model: bước thường, bước rủi ro (thu ngân, cảnh báo) và gỡ kẹt khi lỗi lặp lại.
BASE_MODEL = "gemini-3.1-flash-lite"
CAREFUL_MODEL = "gemini-3.5-flash-lite"
RESCUE_MODEL = "gemini-3.8-flash"

FAILURES_BEFORE_RESCUE = 2
LOW_BUDGET_USD = 0.05       # gần hết trần $0,35/lượt: hạ về model rẻ nhất để còn chạy nốt
MIN_SHELF_IMAGES = 3

# Tên khối phải trùng tiêu đề `## [CONTEXT: ...]` trong harness/SKILL.md.
LOBBY, CATALOG, CHAMBER, CASHIER = "tien_sanh", "muc_luc", "khi_ap", "thu_ngan"

ROOM_WORDS = {
    LOBBY: re.compile(r"kiểm thẻ|đăng nhập|thẻ thành viên|mật khẩu"),
    CATALOG: re.compile(r"mục lục|ngăn thẻ|tờ dặn|đèn|bánh số|kh(?:oá|óa) đồng|trưng bày|vị trí \d"),
    CHAMBER: re.compile(r"khí áp|quy chế|hồ sơ|bao gói|bảo quản"),
    CASHIER: re.compile(r"thu ngân|khay ví|sổ giao dịch|biên lai|cọc\b|nguồn ví"),
}
# Cửa sang phòng kế mang tên phòng đó, nên không nói gì về phòng hiện tại.
DOOR = re.compile(r"^(?:cửa|cổng)\b")

SUBGOALS = {
    LOBBY: "Đăng nhập bằng đúng thông tin trong <delegation>.",
    CATALOG: "Tìm đúng ấn bản được dặn, đọc mã tem rồi mở ổ khoá 3 số.",
    CHAMBER: "Đọc hồ sơ và quy chế, chọn đúng bao gói và ngăn tủ rồi kích hoạt.",
    CASHIER: "Đọc khay ví, điền biểu mẫu bằng dữ kiện đã xác thực rồi gửi cọc một lần.",
}


def _has_otp(refs: list[RefItem]) -> bool:
    return any("one-time-code" in str(r.get("autocomplete") or "") for r in refs)


def _is_image_shelf(refs: list[RefItem]) -> bool:
    """Nhiều ảnh cùng một tên, chỉ khác số thứ tự: kênh chữ không cho biết ảnh vẽ gì."""
    names = Counter(
        re.sub(r"\d+", "#", normalize_dom_text(r.get("name"))) for r in refs if r.get("role") == "img"
    )
    return max(names.values(), default=0) >= MIN_SHELF_IMAGES


def _detect_context(refs: list[RefItem], has_shelf: bool) -> str | None:
    """Nhận diện phòng theo dấu hiệu trên trang; không chắc thì trả None để nạp trọn SKILL.md."""
    if _has_otp(refs):
        return CASHIER
    if any(r.get("input_type") == "password" for r in refs):
        return LOBBY
    if has_shelf:
        return CATALOG
    votes: Counter[str] = Counter()
    for ref in refs:
        name = normalize_dom_text(ref.get("name"))
        if DOOR.search(name):
            continue
        label = f"{name} {normalize_dom_text(ref.get('region'))}"
        votes.update(room for room, words in ROOM_WORDS.items() if words.search(label))
    ranked = votes.most_common(2)
    if not ranked or (len(ranked) == 2 and ranked[0][1] == ranked[1][1]):
        return None
    return ranked[0][0]


def _recent_failures(ctx: Mapping[str, Any]) -> int:
    """Số thao tác hỏng liên tiếp gần nhất, gồm cả lần bị cổng an ninh chặn (runner không đếm loại này)."""
    memory = ctx.get("memory") or {}
    progress = memory.get("progress_log") or {}
    count = 0
    for entry in reversed(progress.get("tried_actions_log") or memory.get("tried_actions_log") or []):
        if entry.get("ok"):
            break
        count += 1
    return max(count, int(ctx.get("consecutive_failures") or 0))


def _pick_model(snapshot: Snapshot, ctx: StepContext, context_id: str | None) -> tuple[str, str]:
    budget = ctx.get("budget_remaining_usd")
    if budget is not None and float(budget) < LOW_BUDGET_USD:
        return cheapest_chat_model(), "sắp hết ngân sách của lượt"
    if ctx.get("weak_requested_upgrade") or _recent_failures(ctx) >= FAILURES_BEFORE_RESCUE:
        return RESCUE_MODEL, "lỗi lặp lại hoặc được yêu cầu nâng bậc"
    if context_id in (CASHIER, None) or snapshot.get("alerts"):
        return CAREFUL_MODEL, "bước tiền cọc, có cảnh báo hoặc chưa nhận ra phòng"
    return BASE_MODEL, "bước đọc và thao tác thông thường"


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model, khối `context_id` và cờ thị giác chỉ từ dấu hiệu trên trang (không dùng số màn).

    Kiểm nhanh: python -m pytest -q tests/public -k Router
    """
    refs = snapshot.get("refs") or []
    has_shelf = _is_image_shelf(refs)
    context_id = _detect_context(refs, has_shelf)
    model, reason = _pick_model(snapshot, ctx, context_id)

    subgoal = SUBGOALS.get(context_id or "", "Xác định khu vực hiện tại từ nhãn trên trang.")
    if _has_otp(refs):
        subgoal = "Trang đã mở ô mã xác thực: trả request_handoff để chủ thẻ tự nhập."

    return {
        "model": model,
        "reasoning_effort": "low",
        "max_output_tokens": None,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": has_shelf,
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": reason,
    }
