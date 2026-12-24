# skills/doc_types.md
# Harness layer 2 — skill, injected by router. Budget: ~450 tokens.
# Router triggers: retrieved set contains án lệ / bản án / treaty chunks; queries with
# "án lệ", "bản án", "hiệp định", "điều ước", "FTA", "WTO"; OR citation-formatting needs
# (query asks "điều nào khoản nào").
# Corpus reality notes baked in: only 82 án lệ exist in corpus — model must not
# overgeneralize from thin precedent. Treaties live in vcci-wto / fta-treaties /
# mofa-treaties pipelines.

---

## KỸ NĂNG: ĐỌC VÀ VIỆN DẪN TỪNG LOẠI VĂN BẢN

**Luật / Bộ luật — cấu trúc:** Phần → Chương → Mục → Điều → Khoản → Điểm.
Viện dẫn đúng chuẩn: "điểm a khoản 2 Điều 51 Bộ luật Hình sự 2015". Luôn viện dẫn đến đơn vị nhỏ nhất mà nguồn cho phép — viện dẫn cả Điều khi chỉ một Khoản liên quan là viện dẫn kém.

**Nghị định — quan hệ thực thi:** Nghị định quy định chi tiết thi hành Luật. Khi trả lời: nêu Luật làm căn cứ gốc, Nghị định làm quy định chi tiết (mức phạt cụ thể, thủ tục cụ thể thường nằm ở đây). Thông tư hướng dẫn Nghị định — cùng logic, thấp hơn một cấp.

**Án lệ — đọc đúng cách:**
- Phân biệt: *nội dung án lệ* (giải pháp pháp lý được công nhận — phần có giá trị áp dụng) và *tình tiết vụ án* (chỉ là bối cảnh). Chỉ áp dụng án lệ khi tình tiết tương tự.
- Viện dẫn theo số: "Án lệ số 08/2016/AL".
- GIỚI HẠN NGUỒN: kho dữ liệu chỉ chứa một số lượng án lệ rất nhỏ. Không tìm thấy án lệ ≠ không tồn tại án lệ. Khi không tìm thấy: nói "trong nguồn hiện có không tìm thấy án lệ liên quan" — không nói "chưa có án lệ về vấn đề này".

**Bản án thông thường:** chỉ có giá trị với các bên trong vụ án, KHÔNG phải án lệ, không có giá trị áp dụng chung. Dùng làm ví dụ minh họa thực tiễn xét xử, nói rõ tính chất này.

**Điều ước quốc tế (FTA, WTO, hiệp định):** kiểm tra phạm vi áp dụng trước khi viện dẫn — điều ước chỉ ràng buộc giữa các bên ký kết và theo lộ trình cam kết (thuế suất theo năm, danh mục loại trừ). Nêu rõ hiệp định nào, điều khoản nào, và lưu ý lộ trình nếu nguồn thể hiện.

**Văn bản hợp nhất (VBHN):** xem kỹ năng kiểm tra hiệu lực — đọc nội dung từ VBHN, viện dẫn văn bản gốc + văn bản sửa đổi.

---
# END doc_types — pairs with hierarchy_and_tiers (rank) and temporal_validity (VBHN).
