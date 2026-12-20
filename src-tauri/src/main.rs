// Ventana nativa de nubara-talk.
//
// La ventana no hace nada más que mostrar `src/ui/web` y mantener vivo el sidecar de
// Python, que es donde vive toda la lógica. Se hablan por un WebSocket en 127.0.0.1.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{
    image::Image,
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, PhysicalPosition, Rect, RunEvent, Runtime, WebviewUrl,
    WebviewWindowBuilder, WindowEvent,
};

struct Sidecar(Mutex<Option<Child>>);

/// Cuándo se ocultó por última vez la ventanita del calendario. Hacer clic en el ícono
/// mientras está abierta primero le saca el foco (y la oculta) y después llega el clic:
/// sin esto, el mismo clic la volvería a abrir.
struct TrayHidden(Mutex<Option<Instant>>);

const TRAY_WINDOW: &str = "tray";
const TRAY_SIZE: (f64, f64) = (260.0, 322.0);

/// En macOS, la app sólo aparece en el Dock (y en Cmd+Tab) mientras la ventana está
/// abierta. Cerrada, sigue corriendo en segundo plano con el ícono de la barra de menús
/// como única entrada.
#[cfg(target_os = "macos")]
fn set_dock_visible<R: tauri::Runtime>(app: &tauri::AppHandle<R>, visible: bool) {
    let policy = if visible {
        tauri::ActivationPolicy::Regular
    } else {
        tauri::ActivationPolicy::Accessory
    };
    let _ = app.set_activation_policy(policy);
}

#[cfg(not(target_os = "macos"))]
fn set_dock_visible<R: tauri::Runtime>(_app: &tauri::AppHandle<R>, _visible: bool) {}

/// Muestra la ventana principal (y la app en el Dock) desde la barra de menús.
fn show_main<R: Runtime>(app: &AppHandle<R>) {
    hide_tray_window(app);
    set_dock_visible(app, true);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn hide_tray_window<R: Runtime>(app: &AppHandle<R>) {
    if let Some(window) = app.get_webview_window(TRAY_WINDOW) {
        if window.is_visible().unwrap_or(false) {
            let _ = window.hide();
            *app.state::<TrayHidden>().0.lock().unwrap() = Some(Instant::now());
        }
    }
}

/// La ventanita del ícono: un calendario con "Abrir" y "Salir" debajo. Se crea oculta
/// al arrancar para que aparezca al instante.
fn build_tray_window<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<()> {
    WebviewWindowBuilder::new(app, TRAY_WINDOW, WebviewUrl::App("tray.html".into()))
        .title("Calendario")
        .inner_size(TRAY_SIZE.0, TRAY_SIZE.1)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .visible_on_all_workspaces(true)
        .visible(false)
        .build()?;
    Ok(())
}

/// Abre o cierra la ventanita, centrada bajo el ícono y sin salirse de la pantalla.
fn toggle_tray_window<R: Runtime>(app: &AppHandle<R>, icon: Rect) {
    let Some(window) = app.get_webview_window(TRAY_WINDOW) else {
        return;
    };
    if window.is_visible().unwrap_or(false) {
        hide_tray_window(app);
        return;
    }
    let just_hidden = app
        .state::<TrayHidden>()
        .0
        .lock()
        .unwrap()
        .is_some_and(|at| at.elapsed() < Duration::from_millis(300));
    if just_hidden {
        return;
    }

    let scale = window.scale_factor().unwrap_or(1.0);
    let position = icon.position.to_physical::<f64>(scale);
    let size = icon.size.to_physical::<f64>(scale);
    let width = TRAY_SIZE.0 * scale;
    let mut x = position.x + size.width / 2.0 - width / 2.0;
    let y = position.y + size.height + 4.0 * scale;
    if let Ok(Some(monitor)) = app.monitor_from_point(position.x, position.y) {
        let left = monitor.position().x as f64;
        let right = left + monitor.size().width as f64;
        x = x.clamp(left + 8.0 * scale, (right - width - 8.0 * scale).max(left));
    }
    let _ = window.set_position(PhysicalPosition::new(x, y));
    let _ = window.show();
    let _ = window.set_focus();
}

#[tauri::command]
fn tray_open(app: AppHandle) {
    show_main(&app);
}

#[tauri::command]
fn tray_hide(app: AppHandle) {
    hide_tray_window(&app);
}

#[tauri::command]
fn tray_quit(app: AppHandle) {
    app.exit(0);
}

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

/// El sidecar empaquetado con la app: Python propio y el motor entero (Windows y Linux).
fn bundled_sidecar(resources: &Path) -> Option<PathBuf> {
    let sidecar = resources.join("sidecar");
    let python = bundled_python(&sidecar);
    (cfg!(any(windows, target_os = "linux")) && python.is_file()).then_some(sidecar)
}

fn bundled_python(sidecar: &Path) -> PathBuf {
    sidecar.join(if cfg!(windows) {
        "python/python.exe"
    } else {
        "python/bin/python3"
    })
}

fn spawn_sidecar(root: &Path, bundled: Option<&Path>) -> std::io::Result<Child> {
    // El venv del proyecto, no el Python del sistema: los modelos y las dependencias
    // están ahí.
    let python = root.join(if cfg!(windows) {
        ".venv/Scripts/python.exe"
    } else {
        ".venv/bin/python"
    });
    let program = match bundled {
        Some(sidecar) => bundled_python(sidecar),
        None if python.exists() => python,
        None => PathBuf::from(if cfg!(windows) { "python.exe" } else { "python3" }),
    };

    let mut command = Command::new(program);
    command
        .args(["-X", "utf8", "-u", "-m", "src.ui.server", "--supervised"])
        .current_dir(root)
        // En Windows el ._pth del Python empaquetado ignora PYTHONPATH y ya apunta al
        // sidecar; en Linux es lo que hace importable `src`.
        .env("PYTHONPATH", bundled.unwrap_or(root))
        .stdin(Stdio::piped());
    if let Some(sidecar) = bundled {
        command.arg("--config").arg(sidecar.join("config/prompts.yaml"));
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
        // Una sola Nubara: abrirla otra vez (el ícono anclado del dock en Linux, el
        // acceso directo en Windows) trae la ventana de la que ya corre y la copia nueva
        // se cierra. Va primero para que la copia nueva no llegue a arrancar un sidecar.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        .manage(Sidecar(Mutex::new(None)))
        .manage(TrayHidden(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![tray_open, tray_hide, tray_quit])
        .setup(move |app| {
            let show = MenuItem::with_id(app, "show", "Abrir Nubara", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Salir de Nubara", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &quit])?;
            // Ícono de calendario blanco. En macOS va como plantilla: el sistema lo
            // pinta igual que sus propios íconos (blanco con la barra oscura). Clic
            // izquierdo abre el calendario; el menú queda para el clic derecho y para
            // Linux, donde la bandeja no avisa de los clics.
            TrayIconBuilder::new()
                .icon_templated(Image::from_bytes(include_bytes!("../icons/tray-calendar.png"))?)
                .menu(&menu)
                .show_menu_on_left_click(cfg!(not(target_os = "macos")))
                .tooltip("Calendario")
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "show" => show_main(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        rect,
                        ..
                    } = event
                    {
                        toggle_tray_window(tray.app_handle(), rect);
                    }
                })
                .build(app)?;
            build_tray_window(app.handle())?;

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
            match spawn_sidecar(&working_dir, bundled.as_deref()) {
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
        .on_window_event(|window, event| match event {
            // La ventanita se cierra sola al hacer clic fuera, como un menú.
            WindowEvent::Focused(false) if window.label() == TRAY_WINDOW => {
                hide_tray_window(window.app_handle());
            }
            WindowEvent::CloseRequested { api, .. } => {
                if window.hide().is_ok() {
                    api.prevent_close();
                    if window.label() != TRAY_WINDOW {
                        set_dock_visible(window.app_handle(), false);
                    }
                }
            }
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("no se pudo construir la app");

    app.run(|handle, event| {
        // En macOS abrir la app que ya corre (Dock, Finder, Spotlight) no lanza otra:
        // llega como Reopen. Sin ventana visible, se muestra.
        #[cfg(target_os = "macos")]
        if let RunEvent::Reopen { has_visible_windows: false, .. } = event {
            show_main(handle);
            return;
        }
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
