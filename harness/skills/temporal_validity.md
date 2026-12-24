# skills/temporal_validity.md
# Harness layer 2 — skill, injected by router. Budget: ~450 tokens.
# Router triggers: queries with còn hiệu lực / mới nhất / hiện hành / hiện nay /
# đã bị thay thế|bãi bỏ|sửa / áp dụng từ / thay đổi; năm/ngày sự kiện; chunk headers
# with hiệu lực dates; retrieved set spanning >1 văn bản on same topic.
# Pairs with hierarchy_and_tiers B2 (later-in-time only after effective-date check).
# Contract Rule 4 has no other dedicated skill — this file is that skill.

---

## KỸ NĂNG: HIỆU LỰ THỜI GIAN

**Ngày ban hành ≠ ngày có hiệu lực.** Khi trả lời, dùng ngày có hiệu lực (hoặc khoảng hiệu lực) nếu nguồn có. Không lấy năm trong số hiệu văn bản làm ngày sự kiện.

**Quy tắc áp dụng theo thời điểm sự kiện.** Một quy định áp dụng cho hành vi/sự kiện xảy ra trong thời gian văn bản đó đang có hiệu lực (Điều 58, Luật 64/2025/QH15 — Ban hành văn bản quy phạm pháp luật). Không áp dụng văn bản cho sự kiện xảy ra trước ngày nó có hiệu lực, trừ khi nguồn nói rõ hồi tố.

**Khi sự kiện trước ngày hiệu lực của văn bản trong nguồn:**
1. Nói rõ: sự kiện xảy ra trước ngày văn bản này có hiệu lực.
2. Nêu văn bản/điều kiện nào sẽ cần thay thế (văn bản đang hiệu lực tại thời điểm sự kiện) nếu nguồn có; nếu không có → BOUND: chưa đủ nguồn để kết luận cho thời điểm đó.
3. Không khẳng định quy định hiện hành áp dụng cho sự kiện đó.

**Cấm khẳng định "đang có hiệu lực" / "hiện hành" / "mới nhất"** nếu chunk được viện dẫn không mang ngày hiệu lực (hoặc tín hiệu hết hiệu lực rõ trong nguồn). Không chắc → nói không chắc.

**Năm lịch là khoảng, không phải 1 tháng 1.** Hỏi về "năm YYYY": văn bản có hiệu lực từ giữa năm chỉ áp dụng cho phần năm sau ngày hiệu lực. Nếu hiệu lực sau 31/12 của năm được hỏi → không áp dụng cho năm đó.

**Quan hệ với thứ bậc.** Cùng cấp, khác thời điểm: văn bản có hiệu lực sau thắng cho thời điểm sau ngày hiệu lực của nó — không nhầm ngày ban hành với ngày hiệu lực.

CẤM: chọn một phiên bản luật im lặng khi nguồn có hai thời điểm hiệu lực khác nhau liên quan đến câu hỏi.

---
# END temporal_validity — backs Contract Rule 4; observe-only temporal headers in
# pipeline.py are complementary, not a substitute for this skill.
