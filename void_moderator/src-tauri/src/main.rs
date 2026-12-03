#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::process::Command;
use tauri::webview::Cookie;
use tauri::{Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_plugin_opener::OpenerExt;

fn open_local(window: &WebviewWindow, target: Url, port: u16) {
    let window = window.clone();
    std::thread::spawn(move || {
        let result = Command::new("/python/.venv/bin/python")
            .arg("/python/bin/void_chat_desktop.py")
            .env("VOID_CHAT_PORT", port.to_string())
            .output()
            .map_err(|error| format!("Could not launch chat: {error}"))
            .and_then(|output| {
                if output.status.success() {
                    String::from_utf8(output.stdout).map_err(|_| "Invalid local session.".to_owned())
                } else {
                    Err(String::from_utf8_lossy(&output.stderr).trim().to_owned())
                }
            });
        let ui = window.clone();
        let _ = window.run_on_main_thread(move || {
            let result = result.and_then(|token| {
                let cookie = Cookie::build(("vc_session", token.trim().to_owned()))
                    .domain("127.0.0.1")
                    .path("/")
                    .http_only(true)
                    .same_site(tauri::webview::cookie::SameSite::Strict)
                    .build();
                ui.set_cookie(cookie)
                    .and_then(|()| ui.navigate(target))
                    .map_err(|error| format!("Could not open moderator dashboard: {error}"))
            });
            if let Err(error) = result {
                let message = serde_json::to_string(&error).expect("serialize error string");
                let _ = ui.eval(format!("document.getElementById('status').textContent = {message}"));
                eprintln!("{error}");
            }
        });
    });
}

fn main() {
    #[cfg(target_os = "linux")]
    if std::env::var_os("WEBKIT_DISABLE_DMABUF_RENDERER").is_none() {
        std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
    }

    let port: u16 = std::env::var("VOID_CHAT_PORT")
        .unwrap_or_else(|_| "8010".into())
        .parse()
        .expect("VOID_CHAT_PORT must be a port number");
    let override_url = std::env::var("VOID_MODERATOR_URL").ok();
    let local = override_url.is_none();
    let target = override_url.unwrap_or_else(|| format!("http://127.0.0.1:{port}/ui/"));
    let target = Url::parse(&target).expect("VOID_MODERATOR_URL must be a full URL");
    let allowed = target.origin();

    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .setup(move |app| {
            let handle = app.handle().clone();
            let allowed = allowed.clone();
            let start = if local {
                WebviewUrl::App("index.html".into())
            } else {
                WebviewUrl::External(target.clone())
            };
            let window = WebviewWindowBuilder::new(app, "main", start)
                .title("Moderator AI Control Hub")
                .inner_size(1440.0, 900.0)
                .min_inner_size(1000.0, 650.0)
                .on_navigation(move |url| {
                    if url.origin() == allowed || (local && url.scheme() == "tauri" && url.host_str() == Some("localhost")) {
                        return true;
                    }
                    if matches!(url.scheme(), "http" | "https" | "mailto") {
                        let _ = handle.opener().open_url(url.as_str(), None::<&str>);
                    }
                    false
                })
                .build()?;
            if local {
                let state = std::env::var_os("VOID_CHAT_STATE").map(std::path::PathBuf::from)
                    .unwrap_or_else(|| std::path::PathBuf::from(std::env::var_os("HOME").unwrap()).join(".local/state/void-chat"));
                std::fs::create_dir_all(&state)?;
                let lease = std::fs::OpenOptions::new().create(true).append(true)
                    .open(state.join(format!("window-{port}.lock")))?;
                lease.lock_shared()?;
                let lease = std::sync::Mutex::new(Some(lease));
                window.on_window_event(move |event| {
                    if matches!(event, tauri::WindowEvent::Destroyed) {
                        lease.lock().unwrap().take();
                    }
                });
                open_local(&window, target.clone(), port);
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running Void Moderator");
}
