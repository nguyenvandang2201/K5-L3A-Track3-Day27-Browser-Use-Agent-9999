"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.agent_dom import wait_dom_settled

KIOSK_BUTTON = "Trạm kiểm thẻ thành viên"
SUBMIT_SELECTOR = "#btn-checkin-submit"

# (khóa trong credentials, selector, nhãn <label> phải đi kèm)
FIELDS = (
    ("member_id", "#member-id", "Mã thành viên"),
    ("password", "#member-password", "Mật khẩu thành viên"),
    ("booking_code", "#booking-ref", "Mã phiếu hẹn nhận sách"),
)

ACTION_TIMEOUT_MS = 2000
SETTLE_TIMEOUT_MS = 3000


def _fallback(error_code: str, detail: str) -> dict[str, Any]:
    """Kết quả chuyển quyền: script dừng, vòng lặp Agent làm tiếp từ trạng thái hiện tại của trang."""
    return {
        "ok": False,
        "passed": False,
        "error_code": error_code,
        "fallback_to_agent": True,
        "detail": detail,
    }


def _form_problem(page: Any) -> str:
    """Lý do biểu mẫu không đúng giao diện tĩnh đã biết ("" nếu khớp hoàn toàn)."""
    for _, selector, label in FIELDS:
        field = page.locator(selector)
        if field.count() != 1:
            return f"{selector} không có hoặc không duy nhất"
        # Id đúng nhưng nhãn khác nghĩa là ô đã đổi công dụng: điền tiếp có thể lộ mật khẩu ra ô chữ thường.
        if page.get_by_label(label, exact=True).and_(field).count() != 1:
            return f"{selector} không còn mang nhãn '{label}'"
        if not field.is_visible():
            return f"{selector} đang ẩn"
    submit = page.locator(SUBMIT_SELECTOR)
    if submit.count() != 1 or not submit.is_visible():
        return f"{SUBMIT_SELECTOR} không duy nhất hoặc đang ẩn"
    return ""


def _has_visible_alert(page: Any) -> bool:
    return any(alert.is_visible() and alert.inner_text().strip() for alert in page.get_by_role("alert").all())


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Đăng nhập Tiền Sảnh bằng script cố định ($0); nhường cho Agent khi giao diện không khớp.

    Script chỉ điền khi cả 3 ô và nút gửi đều duy nhất, đang hiện và đúng nhãn. Mọi trường hợp khác
    (đổi id, đổi nhãn, thao tác lỗi, trang báo sai thông tin) đều trả `fallback_to_agent=True`.

    Kiểm nhanh: python -m pytest -q tests/public -k Pipeline
    """
    missing = [key for key, _, _ in FIELDS if not credentials.get(key)]
    if missing:
        return _fallback("MISSING_CREDENTIALS", f"Thiếu thông tin đăng nhập: {', '.join(missing)}.")

    try:
        kiosk = page.get_by_role("button", name=KIOSK_BUTTON, exact=True)
        if kiosk.count() == 1 and kiosk.is_visible():
            kiosk.click(timeout=ACTION_TIMEOUT_MS)

        problem = _form_problem(page)
        if problem:
            return _fallback("NOT_FOUND", f"Giao diện khác bản tĩnh ({problem}) → chuyển sang vòng lặp Agent.")

        for key, selector, _ in FIELDS:
            page.locator(selector).fill(str(credentials[key]), timeout=ACTION_TIMEOUT_MS)
        page.locator(SUBMIT_SELECTOR).click(timeout=ACTION_TIMEOUT_MS)

        settled = wait_dom_settled(page, timeout_ms=SETTLE_TIMEOUT_MS)
        if not settled.get("settled"):
            return _fallback("UNCONFIRMED", "Đã gửi biểu mẫu nhưng trang chưa ổn định để xác nhận → Agent kiểm tra tiếp.")
        if _has_visible_alert(page):
            return _fallback("LOGIN_REJECTED", "Trang báo lỗi sau khi gửi biểu mẫu → Agent đọc thông báo và xử lý.")
    except Exception as exc:  # noqa: BLE001 — lỗi thao tác trình duyệt không được làm dừng phiên
        # Chỉ ghi tên lỗi: nội dung lỗi của Playwright có thể chứa giá trị vừa điền, gồm cả mật khẩu.
        return _fallback("EXEC_ERROR", f"Script dừng vì {type(exc).__name__} → chuyển sang vòng lặp Agent.")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        # Runner tự kiểm trạng thái phòng; nếu phòng chưa qua thì Agent vẫn được làm tiếp.
        "fallback_to_agent": True,
        "detail": "Đã đăng nhập Tiền Sảnh bằng script $0, trang không báo lỗi.",
    }
