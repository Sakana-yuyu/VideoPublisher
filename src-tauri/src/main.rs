#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use serde_json::Value;
use std::{
    io::{BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    process::{Child, ChildStdout, Command, Stdio},
    sync::{Arc, Mutex},
};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Manager,
};

struct Worker {
    process: Child,
    output: BufReader<ChildStdout>,
}
type Bridge = Arc<Mutex<Worker>>;

impl Worker {
    fn start(app: &tauri::App) -> Result<Self, Box<dyn std::error::Error>> {
        let mut cmd = if cfg!(debug_assertions) {
            let base = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .unwrap();
            let mut python = Command::new(base.join(".venv/Scripts/python.exe"));
            python.arg(base.join("backend/main.py"));
            python
        } else {
            Command::new(app.path().resource_dir()?.join("worker/publisher.exe"))
        };
        let mut process = cmd
            .arg(app.path().app_local_data_dir()?.join("publisher"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(0x08000000)
            .spawn()?;
        let output = BufReader::new(process.stdout.take().unwrap());
        Ok(Self { process, output })
    }

    fn request(&mut self, payload: Value) -> Result<Value, String> {
        let error = "后台服务已断开，请从托盘退出后重新打开";
        let input = self.process.stdin.as_mut().ok_or(error)?;
        writeln!(input, "{payload}").map_err(|_| error)?;
        let mut line = String::new();
        self.output.read_line(&mut line).map_err(|_| error)?;
        let result: Value = serde_json::from_str(&line).map_err(|_| error)?;
        if let Some(msg) = result["error"].as_str() {
            return Err(msg.to_owned());
        }
        Ok(result["data"].clone())
    }
}

#[tauri::command]
async fn rpc(state: tauri::State<'_, Bridge>, payload: Value) -> Result<Value, String> {
    let state = Arc::clone(&state);
    tauri::async_runtime::spawn_blocking(move || {
        state.lock().map_err(|_| "后台繁忙")?.request(payload)
    })
    .await
    .map_err(|_| "后台调用异常")?
}

fn show(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show(app)))
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![rpc])
        .setup(|app| {
            app.manage(Arc::new(Mutex::new(Worker::start(app)?)));
            let open = MenuItem::with_id(app, "open", "打开映发", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出（中断后台任务）", true, None::<&str>)?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("映发 · 视频发布")
                .menu(&Menu::with_items(app, &[&open, &quit])?)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "quit" => app.exit(0),
                    "open" => show(app),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = ev
                    {
                        show(tray.app_handle());
                    }
                })
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("映发启动失败");
}
