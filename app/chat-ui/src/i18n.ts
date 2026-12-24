export type Lang = "vi" | "en";

export const UI = {
  welcome: {
    vi: "Xin chào! Tôi là trợ lý pháp lý của bạn.\n\nHãy đặt câu hỏi về pháp luật Việt Nam — tôi sẽ tra cứu trong cơ sở dữ liệu và trích dẫn nguồn.",
    en: "Hello! I'm your Vietnamese legal assistant.\n\nAsk any question about Vietnamese law — I'll search the database and cite sources.",
  },
  inputPlaceholder: {
    vi: "Hỏi về pháp luật Việt Nam...",
    en: "Ask about Vietnamese law...",
  },
  inputPlaceholderInline: {
    vi: "Hỏi về pháp luật Việt Nam...  (Enter để gửi, Shift+Enter xuống dòng)",
    en: "Ask about Vietnamese law...  (Enter to send, Shift+Enter for newline)",
  },
  inputHint: {
    vi: "Enter để gửi · Shift+Enter để xuống dòng",
    en: "Enter to send · Shift+Enter for newline",
  },
  unaccentedQueryNotice: {
    vi: "Câu hỏi không có dấu tiếng Việt có thể làm kết quả tra cứu kém chính xác; bạn nên nhập đầy đủ dấu nếu có thể.",
    en: "Vietnamese questions without diacritics may reduce lookup accuracy; please include the diacritics when possible.",
  },
  newConversation: {
    vi: "Cuộc trò chuyện mới",
    en: "New conversation",
  },
  noHistory: {
    vi: "Chưa có cuộc trò chuyện nào",
    en: "No conversations yet",
  },
  history: {
    vi: "Lịch sử",
    en: "History",
  },
  deleteConversation: {
    vi: "Xoá cuộc trò chuyện",
    en: "Delete conversation",
  },
  menu: {
    vi: "Menu",
    en: "Menu",
  },
  lmStatus: {
    checking: { vi: "LM Studio: Đang kiểm tra", en: "LM Studio: Checking" },
    online: { vi: "LM Studio: Sẵn sàng", en: "LM Studio: Ready" },
    offline: {
      vi: "LM Studio: Ngoại tuyến",
      en: "LM Studio: Offline",
    },
  },
  backendStatus: {
    checking: { vi: "Máy chủ: Đang kiểm tra", en: "Server: Checking" },
    online: { vi: "Máy chủ: Sẵn sàng", en: "Server: Ready" },
    offline: {
      vi: "Máy chủ: Ngoại tuyến",
      en: "Server: Offline",
    },
  },
  // Rotating status phrases shown while /chat is pending — formal legal voice.
  loadingPhrases: {
    vi: [
      "Đang tìm văn bản liên quan",
      "Đang đối chiếu các điều khoản",
      "Đang kiểm tra hiệu lực văn bản",
      "Đang kiểm tra nguồn trích dẫn",
      "Đang tổng hợp thông tin",
      "Đang rà soát câu trả lời",
    ],
    en: [
      "Finding relevant legal documents",
      "Cross-checking the provisions",
      "Checking document validity",
      "Checking citation sources",
      "Organizing the information",
      "Reviewing the answer",
    ],
  },
  reasoningTrace: {
    vi: "Quy trình kiểm chứng",
    en: "Reasoning trace",
  },
  verdict: {
    verified: { vi: "Đã kiểm chứng", en: "Verified" },
    partial: { vi: "Đã kiểm chứng một phần", en: "Verified with gaps" },
    notFound: { vi: "Không tìm thấy điều luật trong nguồn", en: "Not in sources" },
    flagged: { vi: "Cần rà soát", en: "Review needed" },
    unverified: { vi: "Chưa thể kiểm chứng", en: "Unverified" },
    outsideLegal: { vi: "Không trả lời từ nguồn pháp luật", en: "Outside legal sources" },
    error: { vi: "Lỗi kỹ thuật", en: "Error" },
  },
  systemError: {
    title: {
      vi: "Không thể trả lời — lỗi hệ thống",
      en: "Could not answer — system error",
    },
    hint: {
      vi: "Đây là lỗi kỹ thuật, không phải kết luận về nội dung pháp luật.",
      en: "This is a technical failure, not a statement about what the law says.",
    },
  },
  chat: {
    headline: { vi: "Bạn cần tra cứu điều gì?", en: "What do you need to look up?" },
    subline: {
      vi: "Tìm trong hơn 1,8 triệu đoạn văn bản pháp luật Việt Nam và trích dẫn nguồn.",
      en: "Searches more than 1.8 million passages of Vietnamese law and cites its sources.",
    },
    examples: {
      vi: [
        "Thời gian thử việc tối đa với công việc cần trình độ đại học là bao lâu?",
        "Điều 35 Bộ luật Lao động 45/2019/QH14 quy định gì?",
        "Người lao động nghỉ việc phải báo trước bao nhiêu ngày?",
      ],
      en: [
        "Thời gian thử việc tối đa với công việc cần trình độ đại học là bao lâu?",
        "Điều 35 Bộ luật Lao động 45/2019/QH14 quy định gì?",
        "Người lao động nghỉ việc phải báo trước bao nhiêu ngày?",
      ],
    },
    whoAnswers: { vi: "Mô hình trả lời", en: "Model that answers" },
    autoDetail: { vi: "Gemini 3.1 Flash Lite", en: "Gemini 3.1 Flash Lite" },
    noLocalModel: { vi: "Chưa nạp mô hình nào", en: "No model loaded" },
    send: { vi: "Gửi câu hỏi", en: "Send question" },
  },
  errorHelp: {
    NO_GOOGLE_KEY: {
      vi: "Chưa có khoá Google AI Studio. Mở Cài đặt, mục Nhà cung cấp, và thêm một khoá.",
      en: "There is no Google AI Studio key. Open Settings, Providers, and add one.",
    },
    CONTEXT_TOO_SMALL: {
      vi: "Cửa sổ ngữ cảnh quá nhỏ cho câu hỏi này. Mở Cài đặt, mục LM Studio, chọn 16k rồi nạp lại mô hình.",
      en: "The context window is too small for this question. Open Settings, LM Studio, choose 16k and reload the model.",
    },
    NO_LOCAL_MODEL: {
      vi: "LM Studio chưa nạp mô hình nào. Mở Cài đặt, mục LM Studio, và nạp một mô hình.",
      en: "No model is loaded in LM Studio. Open Settings, LM Studio, and load one.",
    },
  },
  settings: {
    title: { vi: "Cài đặt", en: "Settings" },
    tabs: {
      providers: { vi: "Nhà cung cấp", en: "Providers" },
      lmstudio: { vi: "LM Studio", en: "LM Studio" },
      connection: { vi: "Kết nối", en: "Connection" },
    },
    apiKey: { vi: "Khoá API", en: "API key" },
    model: { vi: "Mô hình", en: "Model" },
    googleKeyN: { vi: "Khoá API", en: "API key" },
    googleHint: {
      vi: "Tối đa 4 khoá. Giữ chuột trái và kéo để đổi thứ tự.",
      en: "Up to 4 keys. Hold the left mouse button and drag to reorder.",
    },
    save: { vi: "Lưu cài đặt", en: "Save settings" },
    saving: { vi: "Đang áp dụng…", en: "Applying…" },
    saved: { vi: "Đã áp dụng", en: "Applied" },
    saveFailed: { vi: "Không thể áp dụng", en: "Could not apply" },
    close: { vi: "Đóng", en: "Close" },
    keepKeyHint: {
      vi: "Để nguyên dấu chấm để giữ khoá hiện tại.",
      en: "Leave the dots untouched to keep the current key.",
    },
    // LM Studio tab
    lmModels: { vi: "Mô hình cục bộ", en: "Local models" },
    lmLoaded: { vi: "Đang chạy", en: "Running" },
    lmNotLoaded: { vi: "Chưa nạp", en: "Not loaded" },
    lmLoad: { vi: "Nạp", en: "Load" },
    lmUnload: { vi: "Gỡ", en: "Unload" },
    lmLoading: { vi: "Đang nạp…", en: "Loading…" },
    lmUnloading: { vi: "Đang gỡ…", en: "Unloading…" },
    lmRefresh: { vi: "Làm mới", en: "Refresh" },
    lmUnavailable: {
      vi: "Không kết nối được LM Studio. Kiểm tra ứng dụng đang chạy.",
      en: "Cannot reach LM Studio. Check that the app is running.",
    },
    lmBusy: {
      vi: "Đang có yêu cầu chat — thử lại sau khi hoàn tất.",
      en: "A chat request is in progress — try again when it finishes.",
    },
    lmOneModelNote: {
      vi: "Phần cứng chỉ chạy được một mô hình tại một thời điểm.",
      en: "Hardware supports only one model at a time.",
    },
    contextLength: { vi: "Cửa sổ ngữ cảnh (tokens)", en: "Context window (tokens)" },
    temperature: { vi: "Nhiệt độ", en: "Temperature" },
    systemPrompt: { vi: "Lời nhắc hệ thống", en: "System prompt" },
    openrouterPlaceholder: { vi: "nhà-cung-cấp/tên-mô-hình", en: "provider/model-name" },
    showKey: { vi: "Hiện khoá", en: "Show key" },
    hideKey: { vi: "Ẩn khoá", en: "Hide key" },
    keyAlready: { vi: "Khoá này đã có trong danh sách.", en: "This key is already in the list." },
    // Names follow Google's own models page
    kindLabel: { vi: "Loại mô hình", en: "Type of model" },
    modelKind: {
      general: { vi: "Đa năng", en: "General" },
      image: { vi: "Hình ảnh", en: "Images" },
      video: { vi: "Video", en: "Video" },
      audio: { vi: "Giọng nói", en: "Audio" },
      music: { vi: "Âm nhạc", en: "Music" },
      embedding: { vi: "Embedding", en: "Embedding" },
      agent: { vi: "Công cụ và tác tử", en: "Tools and agents" },
      special: { vi: "Chuyên biệt", en: "Specialised" },
    },
    priceLabel: { vi: "Giá", en: "Price" },
    priceName: {
      all: { vi: "Tất cả", en: "All" },
      free: { vi: "Miễn phí", en: "Free" },
      paid: { vi: "Trả phí", en: "Paid" },
    },
    priceTip: {
      vi: "Theo bảng giá của Google ngày 25/12/2026. Mô hình không có nhãn là Google không ghi rõ, nên chỉ hiện ở mục Tất cả.",
      en: "From Google's price page on 25 Dec 2026. Models without a label are not listed there, so they only show under All.",
    },
    alwaysLatest: { vi: "Luôn dùng bản mới nhất", en: "Always the newest version" },
    noGeneration: { vi: "Khác", en: "Other" },
    free: { vi: "miễn phí", en: "free" },
    paid: { vi: "trả phí", en: "paid" },
    retired: { vi: "Google đã ngừng", en: "retired by Google" },
    cannotAnswer: {
      vi: "Các mô hình mờ không viết được câu trả lời cho VietLaw.",
      en: "Dimmed models cannot write VietLaw's answers.",
    },
    // Google AI Studio card
    keysWord: { vi: "khoá", en: "keys" },
    noKeyYet: {
      vi: "Chưa có khoá nào. VietLaw cần ít nhất một khoá để trả lời câu hỏi.",
      en: "No key yet. VietLaw needs at least one key to answer questions.",
    },
    primaryKey: { vi: "Khoá chính", en: "Primary" },
    primaryKeyTip: {
      vi: "VietLaw luôn dùng khoá này trước. Khi nó hết hạn mức hoặc bị lỗi, khoá ngay bên dưới sẽ thay thế. Kéo một khoá khác lên đầu để đổi khoá chính.",
      en: "VietLaw always uses this key first. When it runs out or fails, the key right below takes over. Drag another key to the top to make it the primary.",
    },
    backupKey: { vi: "Dự phòng", en: "Backup" },
    dragKey: { vi: "Kéo để đổi thứ tự (hoặc dùng phím mũi tên)", en: "Drag to reorder (or use the arrow keys)" },
    addKey: { vi: "Thêm khoá", en: "Add key" },
    add: { vi: "Thêm", en: "Add" },
    pasteKey: { vi: "Dán khoá vào đây", en: "Paste the key here" },
    removeKey: { vi: "Xoá khoá", en: "Remove key" },
    keyStatus: {
      ok: { vi: "Hoạt động", en: "Works" },
      invalid: { vi: "Khoá không hợp lệ", en: "Invalid key" },
      limited: { vi: "Hết hạn mức", en: "Out of quota" },
      unreachable: { vi: "Chưa kiểm tra được", en: "Could not check" },
    },
    pickModel: { vi: "Chọn mô hình", en: "Choose a model" },
    searchModel: { vi: "Tìm mô hình, ví dụ: flash lite", en: "Search models, e.g. flash lite" },
    askingGoogle: { vi: "Đang hỏi Google danh sách mô hình…", en: "Asking Google for its models…" },
    googleListFailed: {
      vi: "Không lấy được danh sách. Kiểm tra khoá hoặc kết nối mạng.",
      en: "Could not get the list. Check the keys or the internet connection.",
    },
    noModelFound: { vi: "Không có mô hình nào khớp.", en: "No model matches." },
    needKeyFirst: {
      vi: "Thêm một khoá trước, rồi danh sách mô hình sẽ hiện ở đây.",
      en: "Add a key first, then the list of models appears here.",
    },
    modelNotOffered: {
      vi: "Google không còn cung cấp mô hình này cho khoá của bạn. Hãy chọn mô hình khác.",
      en: "Google does not offer this model to your key any more. Choose another one.",
    },
    preview: { vi: "thử nghiệm", en: "preview" },
    googleModelUse: {
      vi: "Dùng khi bạn chọn Google AI Studio trong ô chat. Chế độ Auto luôn dùng Gemini 3.1 Flash Lite.",
      en: "Used when you pick Google AI Studio in the chat box. Auto always uses Gemini 3.1 Flash Lite.",
    },
    // LM Studio tab, second generation
    runSettings: { vi: "Thiết lập chạy mô hình", en: "Run settings" },
    resetSampling: { vi: "Đặt lại mặc định", en: "Reset to defaults" },
    runSettingsHint: {
      vi: "Dành cho mô hình LM Studio, có hiệu lực từ câu hỏi tiếp theo. Riêng cửa sổ ngữ cảnh cần nạp lại mô hình.",
      en: "For the LM Studio model, from the next question on. Only the context window needs a reload.",
    },
    estimateFor: { vi: "Ước tính cho", en: "Estimate for" },
    contextTip: {
      vi: "Lượng chữ mô hình nhớ được trong một lần: câu hỏi, tài liệu và câu trả lời. Càng lớn càng tốn bộ nhớ.",
      en: "How much text the model can keep in mind at once: question, documents and answer. Bigger needs more memory.",
    },
    memoryParts: {
      vi: "Mô hình {model} + ngữ cảnh {context} + vùng làm việc {buffer}. Đây là ước tính.",
      en: "Model {model} + context {context} + working space {buffer}. This is an estimate.",
    },
    fit: {
      gpu: { vi: "vừa card đồ hoạ {vram}, chạy nhanh", en: "fits the {vram} graphics card, fast" },
      ram: {
        vi: "lớn hơn card đồ hoạ {vram}, một phần chạy bằng RAM nên chậm hơn",
        en: "bigger than the {vram} graphics card, part of it runs in RAM and is slower",
      },
      too_big: { vi: "quá lớn cho máy này (RAM {ram})", en: "too big for this computer ({ram} RAM)" },
    },
    reloadNote: {
      vi: "Mô hình đang chạy với {now}. Nạp lại để dùng {next}.",
      en: "The model is running with {now}. Reload it to use {next}.",
    },
    reload: { vi: "Nạp lại", en: "Reload" },
    maxTokens: { vi: "Độ dài trả lời tối đa", en: "Longest answer (tokens)" },
    maxTokensTip: {
      vi: "Câu trả lời bị cắt khi chạm mức này. Mô hình có suy nghĩ cần mức cao hơn.",
      en: "The answer is cut off at this length. Models that think need more.",
    },
    temperatureTip: {
      vi: "Độ ngẫu nhiên. 0 là luôn chọn từ chắc chắn nhất, càng cao càng sáng tạo và dễ sai.",
      en: "Randomness. 0 always picks the surest word; higher is more creative and more often wrong.",
    },
    topPTip: {
      vi: "Chỉ chọn trong nhóm từ có tổng xác suất tới mức này. Thấp hơn thì an toàn hơn.",
      en: "Choose only among the words that together reach this probability. Lower is safer.",
    },
    topKTip: { vi: "Chỉ xét bấy nhiêu từ đứng đầu, từ 1 đến 500. Càng nhỏ càng an toàn.", en: "Look only at this many top words, 1 to 500. Smaller is safer." },
    minPTip: {
      vi: "Bỏ các từ quá khó xảy ra so với từ đứng đầu.",
      en: "Drop words that are far less likely than the top word.",
    },
    repeatPenalty: { vi: "Phạt lặp từ", en: "Repeat penalty" },
    repeatPenaltyTip: {
      vi: "Trên 1.00 thì mô hình tránh lặp lại từ. Quá cao làm hỏng số điều luật.",
      en: "Above 1.00 the model avoids repeating words. Too high breaks article numbers.",
    },
    thinking: { vi: "Suy nghĩ trước khi trả lời", en: "Think before answering" },
    thinkingTip: {
      vi: "Mô hình này có thể suy nghĩ trước. Bật thì chậm hơn nhưng thường tốt hơn.",
      en: "This model can think first. On is slower but often better.",
    },
    auto: { vi: "Tự động", en: "Auto" },
    on: { vi: "Bật", en: "On" },
    off: { vi: "Tắt", en: "Off" },
    advanced: { vi: "Nâng cao", en: "Advanced" },
    systemPromptTip: {
      vi: "Trò chuyện thường: mô hình nhận đúng đoạn này. Câu hỏi pháp luật: đoạn này đứng trước quy tắc của VietLaw.",
      en: "Normal chat: the model gets exactly this text. Legal questions: it stands in front of VietLaw's own rules.",
    },
    lmChatHint: {
      vi: "Nạp một mô hình, rồi chọn LM Studio trong ô chat để trò chuyện với nó. Mỗi lần chỉ chạy được một mô hình.",
      en: "Load a model, then pick LM Studio in the chat box to talk to it. Only one model runs at a time.",
    },
    seeAll: { vi: "Xem tất cả {n} mô hình", en: "See all {n} models" },
    searchLocal: { vi: "Tìm mô hình", en: "Search models" },
    allModels: { vi: "Tất cả mô hình", en: "All models" },
    sortBy: { vi: "Sắp xếp", en: "Sort" },
    sortSmall: { vi: "Nhỏ trước", en: "Smallest" },
    sortLarge: { vi: "Lớn trước", en: "Largest" },
    sortName: { vi: "Tên A–Z", en: "Name A–Z" },
    notForChat: { vi: "Không dùng để chat", en: "Not for chat" },
    runsWith: { vi: "đang chạy với", en: "running with" },
    upTo: { vi: "tối đa", en: "up to" },
    // Confirm dialog
    confirmSwitchTitle: { vi: "Chuyển mô hình?", en: "Switch model?" },
    confirmSwitchBody: {
      vi: "{current} đang được nạp. Phần cứng chỉ hỗ trợ một mô hình — mô hình hiện tại sẽ bị gỡ trước khi nạp {next}.",
      en: "{current} is currently loaded. The hardware supports only one model — it will be unloaded before loading {next}.",
    },
    confirmSwitch: { vi: "Gỡ và nạp", en: "Unload & load" },
    cancel: { vi: "Huỷ", en: "Cancel" },
    // Connection tab
    backendUrl: { vi: "Địa chỉ máy chủ API", en: "Backend API URL" },
    backendUrlHint: {
      vi: "Mặc định chạy cục bộ. Đổi địa chỉ này khi triển khai lên máy chủ (vd. Vercel).",
      en: "Defaults to local. Change this when the backend is deployed remotely (e.g. Vercel).",
    },
    lmBaseUrl: { vi: "Địa chỉ LM Studio", en: "LM Studio URL" },
    backendOnline: { vi: "Máy chủ: trực tuyến", en: "Backend: online" },
    backendOffline: { vi: "Máy chủ: ngoại tuyến", en: "Backend: offline" },
  },
} as const;
