// Ventana nativa de nubara-talk.
//
// La ventana no hace nada más que mostrar `src/ui/web` y mantener vivo el sidecar de
// Python, que es donde vive toda la lógica. Se hablan por un WebSocket en 127.0.0.1.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Manager, RunEvent, WindowEvent,
};

struct Sidecar(Mutex<Option<Child>>);

/// Raíz del repo. En desarrollo se corre desde `src-tauri/`; empaquetado, el sidecar
/// se resuelve contra el directorio de recursos del bundle.
fn project_root() -> PathBuf {
    if let Ok(dir) = std::env::var("NUBARA_ROOT") {
        return PathBuf::from(dir);
    }
    let cwd = std::env::current_dir().unwrap_or_default();
    if cwd.join("src/ui/server.py").exists() {
        return cwd;
    }
    if let Some(parent) = cwd.parent() {
        if parent.join("src/ui/server.py").exists() {
            return parent.to_path_buf();
        }
    }
    // Empaquetado, el cwd es "/" y no hay nada que buscar. La ruta del repo queda
    // grabada al compilar: alcanza para una app personal, y es lo que permite correrla
    // desde /Applications, que es donde el sistema la reconoce para darle permisos.
    // Se puede pisar con NUBARA_ROOT.
    let compiled = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    if let Some(parent) = compiled.parent() {
        if parent.join("src/ui/server.py").exists() {
            return parent.to_path_buf();
        }
    }
    cwd
}

/// Sidecar empaquetado dentro del bundle. Windows trae Python y todo el motor; Linux sólo
/// trae el visor LAN, que corre con el `python3` del sistema (ADR-051).
enum Bundled {
    Full(PathBuf),
    Viewer(PathBuf),
}

fn bundled_sidecar(resources: &Path) -> Option<Bundled> {
    let sidecar = resources.join("sidecar");
    if cfg!(windows) && sidecar.join("python/python.exe").is_file() {
        return Some(Bundled::Full(sidecar));
    }
    if cfg!(target_os = "linux") && sidecar.join("src/ui/viewer.py").is_file() {
        return Some(Bundled::Viewer(sidecar));
    }
    None
}

fn spawn_sidecar(root: &Path, bundled: Option<&Bundled>) -> std::io::Result<Child> {
    // El venv del proyecto, no el Python del sistema: los modelos y las dependencias
    // están ahí.
    let python = root.join(if cfg!(windows) {
        ".venv/Scripts/python.exe"
    } else {
        ".venv/bin/python"
    });
    let program = match bundled {
        Some(Bundled::Full(resources)) => resources.join("python/python.exe"),
        Some(Bundled::Viewer(_)) => PathBuf::from("python3"),
        None if python.exists() => python,
        None => PathBuf::from(if cfg!(windows) { "python.exe" } else { "python3" }),
    };
    let module = match bundled {
        Some(Bundled::Viewer(_)) => "src.ui.viewer",
        _ => "src.ui.server",
    };
    let python_path = match bundled {
        Some(Bundled::Viewer(resources)) => resources.as_path(),
        _ => root,
    };

    let mut command = Command::new(program);
    command
        .args(["-X", "utf8", "-u", "-m", module, "--supervised"])
        .current_dir(root)
        .env("PYTHONPATH", python_path)
        .stdin(Stdio::piped());
    if let Some(Bundled::Full(resources)) = bundled {
        command.arg("--config").arg(resources.join("config/prompts.yaml"));
    }
    if bundled.is_some() {
        let log = std::fs::File::create(root.join("sidecar.log"))?;
        command.stderr(Stdio::from(log));
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command.spawn()
}

fn main() {
    let root = project_root();

    let app = tauri::Builder::default()
        .manage(Sidecar(Mutex::new(None)))
        .setup(move |app| {
            let show = MenuItem::with_id(app, "show", "Abrir Nubara Talk", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Salir de Nubara Talk", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &quit])?;
            let mut tray = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Nubara Talk")
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "show" => {
                        if let Some(window) = app.get_webview_window("main") {
                            let _ = window.show();
                            let _ = window.unminimize();
                            let _ = window.set_focus();
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                });
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            tray.build(app)?;

            let bundled = if std::env::var_os("NUBARA_ROOT").is_none() {
                bundled_sidecar(&app.path().resource_dir()?)
            } else {
                None
            };
            let working_dir = if bundled.is_some() {
                let directory = app.path().app_local_data_dir()?;
                std::fs::create_dir_all(&directory)?;
                directory
            } else {
                root.clone()
            };
            match spawn_sidecar(&working_dir, bundled.as_ref()) {
                Ok(child) => {
                    let state = app.state::<Sidecar>();
                    *state.0.lock().unwrap() = Some(child);
                }
                Err(err) => {
                    eprintln!("nubara-talk: no se pudo arrancar el sidecar: {err}");
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.hide().is_ok() {
                    api.prevent_close();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("no se pudo construir la app");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mut child) = handle.state::<Sidecar>().0.lock().unwrap().take() {
                drop(child.stdin.take());
                let deadline = std::time::Instant::now() + std::time::Duration::from_secs(15);
                while std::time::Instant::now() < deadline {
                    match child.try_wait() {
                        Ok(Some(_)) => return,
                        Ok(None) => std::thread::sleep(std::time::Duration::from_millis(50)),
                        Err(_) => break,
                    }
                }
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    });
}
