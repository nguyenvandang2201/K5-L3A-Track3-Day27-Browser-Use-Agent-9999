"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05

# Trần chờ mỗi bước quan sát: tối đa 3 vòng × 3 giây, đủ cho vài lần trang dựng lại mà không treo phiên.
MAX_SETTLE_ROUNDS = 3
SETTLE_TIMEOUT_MS = 3000


def _collect_when_settled(page: Any, snap_id: str) -> dict[str, Any]:
    """Chụp DOM khi trang đã lặng; chụp lại nếu trang kịp bận hoặc điều hướng ngay sau khoảng lặng.

    Hết số vòng mà trang vẫn bận thì trả bản chụp mới nhất, để vòng lặp Agent tự quyết định chờ tiếp.
    """
    raw: dict[str, Any] | None = None
    last_error: Exception | None = None
    for _ in range(MAX_SETTLE_ROUNDS):
        wait_dom_settled(page, timeout_ms=SETTLE_TIMEOUT_MS)
        try:
            raw = collect_raw(page, snap_id)
        except Exception as exc:  # noqa: BLE001 — trang điều hướng giữa lúc chụp làm mất ngữ cảnh JS
            # Bản chụp trước đó thuộc trang cũ, ref của nó không còn dùng được.
            raw, last_error = None, exc
            continue
        if not raw.get("busy") and not raw.get("pending_fetch"):
            break
    if raw is None:
        raise last_error or RuntimeError("Không chụp được DOM")
    return raw


def _is_visible(item: dict[str, Any]) -> bool:
    """Phần tử đủ rõ để người dùng nhìn thấy (opacity hiệu dụng, đã nhân dồn từ các phần tử cha)."""
    opacity = item.get("opacity")
    return opacity is None or float(opacity) >= INVISIBLE_OPACITY


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch từ trình duyệt (tách biệt hoàn toàn khỏi Working Memory).

    - Chờ DOM lặng, hết `aria-busy` và hết fetch rồi mới chụp.
    - Loại phần tử có `opacity < INVISIBLE_OPACITY` khỏi `refs`. Các ref còn lại giữ nguyên số gốc, vì
      `ref_state` / `ref_handle` tra đúng số đó trong trang.
    - Không chèn ghi chú về phần tử bị lọc vào `text`: `text` là bằng chứng để truy nguồn dữ kiện
      nên chỉ chứa chữ có thật trên trang.

    Kiểm nhanh: python -m pytest -q tests/public -k Perception
    """
    snap_id = f"s{seq}"
    raw = _collect_when_settled(page, snap_id)

    refs: list[RefItem] = []
    for it in raw["items"]:
        if not _is_visible(it):
            continue
        refs.append({
            "ref": it["ref"],
            "role": it["role"],
            "name": it["accessible_name"],
            "region": it["region"],
            "in_dialog": it["in_dialog"],
            "tag": it["tag"],
            "input_type": it["input_type"],
            "native_id": it["native_id"],
            "autocomplete": it["autocomplete"],
            "aria_invalid": it["aria_invalid"],
            "described_by": it["described_by"],
            "options": it["options"],
            "checked": it["checked"],
            "href": it["href"],
            "src": it["src"],
            "opacity": it["opacity"],
            "bbox": it["bbox"],
            "fingerprint": it["fingerprint"],
        })

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
