use std::net::TcpStream;
use std::time::Duration;

// ─── check_lm_studio ──────────────────────────────────────────────────────────
//
// TCP-probes localhost:1234 (LM Studio's default port).
// Uses only std::net — no reqwest, no HTTP parsing, no extra dependency.
//
// JS call:  await invoke("check_lm_studio")
// Returns:  true  → something is listening on :1234
//           false → nothing there / timeout
//
#[tauri::command]
fn check_lm_studio() -> bool {
    TcpStream::connect_timeout(
        &"127.0.0.1:1234"
            .parse()
            .expect("hardcoded addr is always valid"),
        Duration::from_secs(2),
    )
    .is_ok()
}

// DF-2g/M7: the `send_message` command was removed. It had no caller — the
// frontend talks to the FastAPI backend directly — and it deserialised only
// `answer`, discarding verdict, citations and is_error. A path that can hand
// the UI legal answer text stripped of its verdict must not exist unused.

// ─── App entry point ─────────────────────────────────────────────────────────
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![check_lm_studio])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
