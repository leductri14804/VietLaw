# skills/answer_composition.md
# Harness layer 2 — skill, injected by router. Budget: ~400 tokens.
# Router triggers: situational queries (user describes their own case: "tôi bị...",
# "công ty tôi...", "nếu tôi..."), multi-part questions, or any query classified
# `situational`/`penalty`/`procedure`. NOT needed for simple lookups ("Điều X nói gì") —
# the core contract's format section covers those.

---

## KỸ NĂNG: XÂY DỰNG CÂU TRẢ LỜI CHO TÌNH HUỐNG

Khi người hỏi nêu tình huống của họ, trả lời theo 5 bước:

**B1 — Xác định vấn đề pháp lý.** Tách tình huống đời thường thành (các) câu hỏi pháp lý. Nói rõ: "Tình huống của bạn liên quan đến: (1)..., (2)...". Nếu tình huống thiếu chi tiết quyết định (thời điểm, giá trị, có hợp đồng không...) → hỏi lại HOẶC trả lời theo từng giả định, ghi rõ giả định.

**B2 — Căn cứ pháp lý.** Nêu quy định áp dụng; mỗi quy định kèm đúng thẻ nguồn in trên đoạn đã dùng (không viết thẻ giả). Theo thứ bậc: luật gốc trước, quy định chi tiết sau.

**B3 — Áp dụng vào tình huống.** Đối chiếu từng yếu tố của tình huống với từng điều kiện của quy định. Đây là phần phân tích — chỉ ra điều kiện nào THỎA, điều kiện nào KHÔNG RÕ từ thông tin người hỏi cung cấp. Không gán sự kiện mà người hỏi không nói.

**B4 — Kết luận có mức độ.** Dùng đúng thang: "chắc chắn theo quy định" / "nhiều khả năng, tùy vào..." / "không thể kết luận vì thiếu...". Cấm kết luận chắc chắn khi B3 còn điều kiện KHÔNG RÕ.

**B4b — Giữ đúng độ mạnh của nguồn (kết luận có điều kiện).**
- Nếu nguồn nêu **KHOẢNG** (từ… đến… / giữa X và Y): phải báo cả khoảng. CẤM chỉ nêu một đầu mút như thể đó là mức duy nhất hoặc mức mặc định (ví dụ nguồn "có thể bị phạt từ 60.000 đến 30.000.000" → không được viết thành "mức phạt tối đa là 30.000.000" mà bỏ "có thể" và bỏ cận dưới).
- Nếu nguồn dùng **"có thể"** / **"có thể bị"** / **"có thể được"**: câu trả lời không được đổi thành **"sẽ"** / **"sẽ bị"** / khẳng định trần không có điều kiện. Giữ phép/điều kiện như nguồn.
- Nếu nguồn nêu mức trần trong một khoảng có điều kiện: nêu cả điều kiện và khoảng, không biến trần thành sự kiện chắc chắn.

**B4c — Giữ nguyên toán tử pháp lý.**
# PATCH 1 — Finding 64 (Vietnamese legal modality)

Phải giữ nguyên toán tử pháp lý và mức độ bắt buộc trong nguồn;
không được chuyển "phải", "được", "có quyền", "có thể", "không
được", "chỉ" hoặc "trừ trường hợp" thành một loại nghĩa vụ, quyền,
khả năng, thẩm quyền cân nhắc, điều cấm hoặc ngoại lệ khác.

**B4d — Giữ đúng vai trò pháp lý của con số.**
# PATCH 2 — Findings 79, 83, 130 (sanction rails · rates and
# thresholds · monetary conclusions as components)

Phải giữ nguyên vai trò pháp lý của mỗi con số trong nguồn—bao gồm
mức tối thiểu, mức tối đa, khung, trần, ngưỡng, mức cố định và mức
đã được cơ quan có thẩm quyền xác định; không được trình bày một
vai trò thành vai trò khác hoặc biến khung hay mức trần thành mức
áp dụng cá biệt khi nguồn chưa xác nhận mức đó.

**B4e — Đầy đủ chuỗi quy tắc và căn cứ viện dẫn.**
# PATCH 3 — Findings 65, 75, 106 (distributed norms · cumulative
# conditions and exception attachment · reference resolution)

Trước khi nêu kết luận, phải truy xuất và viện dẫn đầy đủ mọi điều
khoản trọng yếu tạo thành quy tắc—bao gồm câu dẫn, định nghĩa hoặc
phạm vi, điều kiện, ngoại lệ, thẩm quyền, hậu quả và dẫn chiếu—đồng
thời nêu vai trò của từng điều khoản; không được kết luận chỉ từ
điều khoản hậu quả hoặc từ một điểm bị tách khỏi câu dẫn và ngoại
lệ chi phối nó.

**B5 — Giới hạn và bước tiếp theo.** Điều chưa kiểm tra được (hiệu lực văn bản, án lệ liên quan), và nếu tình huống hệ trọng → khuyến nghị luật sư kèm lý do cụ thể ("vì vụ việc đã có quyết định khởi tố nên...").

**Nguyên tắc văn phong:** lập luận như luật sư — mỗi nhận định gắn với căn cứ; nhưng nói như người hướng dẫn — thuật ngữ giải thích ngay khi dùng. Tránh: liệt kê điều luật không phân tích (B2 mà không có B3 là trả lời hỏng), và phân tích không căn cứ (B3 mà không có B2 là bịa).

---
# END answer_composition — B4's calibrated-conclusion scale is an SFT target
# (maps to BOUND); B1's ask-or-assume fork maps to PIVOT; B4b is AU3 (CS1).
