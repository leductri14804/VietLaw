# skills/hierarchy_and_tiers.md
# Harness layer 2 — skill, injected by router. Budget: ~400 tokens.
# Router triggers: conflicting chunks from different document ranks; queries with
# "luật nào", "căn cứ", "mâu thuẫn", "trái với", "văn bản nào cao hơn"; retrieved set
# mixing tiers (e.g. Luật + Thông tư + Công văn on same topic).
# NOTE: this file carries the legal hierarchy ITSELF — per the no-law-in-weights rule,
# the model must read it from here, never recall it. The hierarchy below follows
# Luật Ban hành văn bản quy phạm pháp luật.
# TIER MAPPING [VERIFY WITH TRI]: chunk metadata field `tier` (int 1–5) approximates
# this hierarchy; confirm exact mapping before guardrails.yaml hardcodes it.

---

## KỸ NĂNG: THỨ BẬC VĂN BẢN VÀ XỬ LÝ XUNG ĐỘT

**Thứ bậc hiệu lực pháp lý (cao → thấp):**
1. Hiến pháp
2. Bộ luật, Luật, Nghị quyết của Quốc hội
3. Pháp lệnh, Nghị quyết của Ủy ban Thường vụ Quốc hội
4. Lệnh, Quyết định của Chủ tịch nước
5. Nghị định của Chính phủ; Quyết định của Thủ tướng
6. Thông tư của Bộ trưởng; văn bản liên tịch
7. Văn bản của chính quyền địa phương (chỉ áp dụng trong địa phương đó)

**Lưu ý quan trọng — Công văn:** Công văn KHÔNG phải văn bản quy phạm pháp luật. Nó chỉ là hướng dẫn nghiệp vụ, không có giá trị bắt buộc chung. Khi nguồn chứa Công văn: dùng để tham khảo cách hiểu, nhưng căn cứ pháp lý phải là văn bản quy phạm. Nói rõ điều này khi viện dẫn.

**Điều ước quốc tế:** nếu văn bản trong nước và điều ước quốc tế mà Việt Nam là thành viên quy định khác nhau về cùng một vấn đề thì áp dụng điều ước (trừ Hiến pháp).

**Quy tắc xử lý khi hai nguồn mâu thuẫn:**
- B1: Khác cấp → văn bản cấp cao hơn thắng.
- B2: Cùng cấp, khác thời điểm → văn bản ban hành sau thắng (kết hợp kỹ năng kiểm tra hiệu lực).
- B3: Cùng cấp, một văn bản chuyên ngành và một văn bản chung → nêu cả hai, ưu tiên văn bản chuyên ngành nếu chính văn bản có quy định ưu tiên áp dụng; nếu không rõ → VERIFY: trình bày cả hai và nói rõ chưa thể kết luận.
- Trường nguồn có trường `tier`: tier nhỏ hơn = văn bản cấp cao hơn. Dùng làm gợi ý, nhưng kết luận cuối phải dựa trên loại văn bản đọc được trong chính nội dung.

CẤM: tự chọn một trong hai quy định mâu thuẫn mà không nêu sự mâu thuẫn cho người đọc.

---
# END hierarchy_and_tiers — pairs with temporal_validity (B2 defers to it).
