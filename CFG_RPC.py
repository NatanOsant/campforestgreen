import os
import re
import sys
import time
import queue
import fcntl
import tempfile
import subprocess
import psutil
import threading
import tkinter as tk
from tkinter import messagebox
from pypresence import Presence
import pystray
from PIL import Image, ImageDraw

try:
    from Xlib import X as XlibX
except Exception:
    XlibX = None

# ========== НАСТРОЙКИ ==========
DEFAULT_CLIENT_ID = "1535240950299885578"
CLIENT_ID = DEFAULT_CLIENT_ID
# Детект игры по названию "Camp Forest Green" (заголовок окна),
# а также по именам процессов игры под Proton/Wine
GAME_TITLE = "Camp Forest Green"
GAME_TITLES = [GAME_TITLE, "Forest Green", "SummerCamp", "Camp Forest"]
GAME_PROCESSES = ["SummerCamp-Win64-Shipping.exe", "SummerCamp.exe"]

# Глобальные переменные
rpc = None
start_time = None
last_status = None
last_update_time = 0
# Как часто переотправлять статус (keepalive и восстановление после reconnect)
KEEPALIVE_INTERVAL = 30
running = True
game_detected = False
tray_icon = None
rpc_connected = False
game_focused = False
game_notified = False
monitor_thread = None

# ========== ПЛАТФОРМА (Linux) ==========

def _resource_path(name):
    """Путь к ресурсу рядом со скриптом или внутри распакованного AppImage."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)

def create_icon():
    """Создаёт иконку для трея"""
    try:
        return Image.open(_resource_path("cfg_icon.png")).resize((64, 64))
    except Exception:
        img = Image.new('RGB', (64, 64), color=(200, 50, 50))
        d = ImageDraw.Draw(img)
        d.text((10, 20), "CFG", fill=(255, 255, 255))
        return img

def _active_window_title():
    """Заголовок активного окна в X11 (аналог GetForegroundWindow + GetWindowText)."""
    try:
        out = subprocess.check_output(["xprop", "-root", "_NET_ACTIVE_WINDOW"], text=True, stderr=subprocess.DEVNULL)
        wid = out.split("#")[-1].strip()
        if not wid or wid == "0x0":
            return ""
        out = subprocess.check_output(["xprop", "-id", wid, "WM_NAME", "_NET_WM_NAME"], text=True, stderr=subprocess.DEVNULL)
        parts = []
        for line in out.splitlines():
            if "=" in line:
                parts.append(line.split("=", 1)[1].strip().strip('"'))
        return " ".join(parts)
    except Exception:
        return ""

def _window_list():
    """Список окон из wmctrl: [(wid, title)]"""
    windows = []
    try:
        out = subprocess.check_output(["wmctrl", "-l"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            parts = line.split(None, 3)
            if len(parts) >= 4:
                windows.append((parts[0], parts[3]))
    except Exception:
        pass
    return windows

def _window_class(wid):
    """WM_CLASS окна (например, steam_app_1782210 у игры под Proton)."""
    try:
        out = subprocess.check_output(["xprop", "-id", wid, "WM_CLASS"], text=True, stderr=subprocess.DEVNULL)
        if "=" in out:
            return out.split("=", 1)[1].strip().strip('"').lower()
    except Exception:
        pass
    return ""

# Окна браузеров/редакторов с "Camp Forest Green" в заголовке не считаем игрой
_IGNORED_CLASSES = ["chrome", "chromium", "firefox", "code", "jetbrains", "discord", "vesktop", "zcode", "nautilus", "nemo"]

def _title_matches(title):
    return any(x.lower() in title.lower() for x in GAME_TITLES)

def _is_game_window(wid, title):
    if not _title_matches(title):
        return False
    cls = _window_class(wid)
    if any(ign in cls for ign in _IGNORED_CLASSES):
        return False
    return True

# ========== ФУНКЦИИ ==========

def show_startup_notification():
    """Показывает уведомление при старте (1 раз)"""
    def show():
        try:
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            root.after(3000, root.destroy)
            messagebox.showinfo("CFG RPC", "✅ Программа запущена!\nОжидание игры...")
            root.destroy()
        except:
            pass
    threading.Thread(target=show, daemon=True).start()

def show_game_notification():
    """Показывает уведомление при обнаружении игры (1 раз)"""
    def show():
        try:
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            root.after(3000, root.destroy)
            messagebox.showinfo("CFG RPC", "🎮 Игра обнаружена!\nRich Presence подключён.")
            root.destroy()
        except:
            pass
    threading.Thread(target=show, daemon=True).start()

def show_reconnect_notification():
    """Показывает уведомление о переподключении"""
    def show():
        try:
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            root.after(3000, root.destroy)
            messagebox.showinfo("CFG RPC", "🔄 RPC переподключён!\nНовый APP ID применён.")
            root.destroy()
        except:
            pass
    threading.Thread(target=show, daemon=True).start()

def get_elapsed_time():
    """Возвращает строку с прошедшим временем"""
    global start_time
    if start_time:
        elapsed = int(time.time() - start_time)
        hours = elapsed // 3600
        minutes = (elapsed % 3600) // 60
        seconds = elapsed % 60
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return "00:00:00"

def get_status_text():
    """Возвращает текст статуса для меню"""
    global game_detected, rpc_connected, game_focused
    
    rpc_status = "✅ Подключён" if rpc_connected else "❌ Не подключён"
    
    if not game_detected:
        return f"📡 RPC: {rpc_status}", "⏳ Ожидание игры..."
    elif game_detected and rpc_connected and game_focused:
        return f"📡 RPC: {rpc_status}", f"🟢 В игре | {get_elapsed_time()}"
    elif game_detected and rpc_connected and not game_focused:
        return f"📡 RPC: {rpc_status}", f"🟡 Вне игры | {get_elapsed_time()}"
    elif game_detected and not rpc_connected:
        return f"📡 RPC: {rpc_status}", "🔴 Игра запущена, RPC ошибка!"
    else:
        return f"📡 RPC: {rpc_status}", "⏳ Ожидание игры..."

def update_tray_title():
    """Обновляет заголовок иконки в трее (статус при наведении)"""
    global tray_icon
    
    if not tray_icon:
        return
    
    line1, line2 = get_status_text()
    tray_icon.title = f"{line1} | {line2}"

def refresh_menu():
    """Обновляет контекстное меню и подсказку"""
    global tray_icon
    if tray_icon:
        tray_icon.menu = create_tray_menu()
        update_tray_title()
    # Подсказка, если открыта, обновится на ближайшем тике (_tick_tooltip)

def is_game_running():
    """Проверяет, запущена ли игра (процесс или окно с названием Camp Forest Green)"""
    for proc in psutil.process_iter(['name']):
        try:
            name = (proc.info['name'] or "").lower()
            if any(g.lower() in name for g in GAME_PROCESSES):
                return True
        except:
            continue
    # Дополнительно: окно игры открыто, даже если процесс назван иначе (Proton/Wine)
    for wid, title in _window_list():
        if _is_game_window(wid, title):
            return True
    return False

def is_game_focused():
    """Проверяет, в фокусе ли окно игры"""
    try:
        active = _active_window_title()
        if not _title_matches(active):
            return False
        # Найти окно активного заголовка и проверить его класс
        for wid, title in _window_list():
            if title == active:
                return _is_game_window(wid, title)
        return True
    except:
        return False

def update_status(status, start_time_val):
    """Обновляет Rich Presence статус"""
    global rpc
    try:
        if status == "playing":
            rpc.update(
                details="В игре",
                large_image="game_icon",
                large_text="Camp Forest Green",
                start=start_time_val
            )
        else:
            rpc.update(
                details="Вне игры",
                large_image="cfg_pause_03",
                large_text="Camp Forest Green",
                start=start_time_val
            )
        return True
    except Exception:
        # Соединение с Discord потеряно - сбросим, чтобы переподключиться
        drop_rpc()
        return False

def connect_rpc():
    """Подключает Rich Presence"""
    global rpc, rpc_connected
    try:
        rpc = Presence(CLIENT_ID)
        rpc.connect()
        rpc_connected = True
        refresh_menu()
        return True
    except Exception as e:
        print(f"Ошибка подключения RPC: {e}")
        rpc_connected = False
        refresh_menu()
        return False

def ensure_rpc():
    """Подключает RPC, если его нет (например, Discord запустился позже)."""
    global rpc, rpc_connected
    if rpc_connected and rpc is not None:
        return True
    # Старое соединение могло умереть - закрываем и пробуем заново
    if rpc is not None:
        try:
            rpc.close()
        except Exception:
            pass
    rpc = None
    rpc_connected = False
    return connect_rpc()

def drop_rpc():
    """Сбрасывает RPC после ошибки обновления."""
    global rpc, rpc_connected
    try:
        if rpc is not None:
            rpc.close()
    except Exception:
        pass
    rpc = None
    rpc_connected = False

def show_settings_dialog():
    """Показывает диалог настроек в отдельном потоке"""
    def dialog_thread():
        global CLIENT_ID
        
        root = tk.Tk()
        root.title("Настройки RPC")
        root.geometry("420x160")
        root.resizable(False, False)
        root.attributes('-topmost', True)
        
        root.update_idletasks()
        x = (root.winfo_screenwidth() // 2) - 210
        y = (root.winfo_screenheight() // 2) - 80
        root.geometry(f"+{x}+{y}")
        
        label = tk.Label(root, text="Введите новый ID приложения Discord:", font=("Arial", 10))
        label.pack(pady=(15, 5))
        
        entry = tk.Entry(root, font=("Arial", 12), width=35)
        entry.insert(0, CLIENT_ID)
        entry.pack(pady=5)
        entry.focus_set()
        entry.select_range(0, tk.END)
        
        result = [None]
        
        def on_ok():
            new_id = entry.get().strip()
            if new_id:
                result[0] = new_id
                root.destroy()
        
        def on_cancel():
            result[0] = None
            root.destroy()
        
        def on_close():
            result[0] = None
            root.destroy()
        
        button_frame = tk.Frame(root)
        button_frame.pack(pady=15)
        
        ok_btn = tk.Button(button_frame, text="OK", command=on_ok, width=10, bg="#4CAF50", fg="white", font=("Arial", 10))
        ok_btn.pack(side=tk.LEFT, padx=10)
        
        cancel_btn = tk.Button(button_frame, text="Отмена", command=on_cancel, width=10, bg="#f44336", fg="white", font=("Arial", 10))
        cancel_btn.pack(side=tk.LEFT, padx=10)
        
        root.protocol("WM_DELETE_WINDOW", on_close)
        root.bind('<Return>', lambda e: on_ok())
        root.bind('<Escape>', lambda e: on_cancel())
        
        root.mainloop()
        
        if result[0] is not None and result[0] != CLIENT_ID:
            old_id = CLIENT_ID
            CLIENT_ID = result[0]
            
            # Показываем уведомление
            def notify():
                try:
                    root2 = tk.Tk()
                    root2.withdraw()
                    root2.attributes('-topmost', True)
                    root2.after(3000, root2.destroy)
                    messagebox.showinfo("Настройки", f"✅ APP ID изменён!\nСтарый: {old_id}\nНовый: {CLIENT_ID}\n\n🔄 Перезапускаю RPC...")
                    root2.destroy()
                except:
                    pass
            threading.Thread(target=notify, daemon=True).start()
            
            # Перезапускаем мониторинг
            restart_monitor()
    
    threading.Thread(target=dialog_thread, daemon=True).start()

def reset_client_id():
    """Сбрасывает CLIENT_ID до стандартного значения"""
    global CLIENT_ID
    
    if CLIENT_ID == DEFAULT_CLIENT_ID:
        def notify():
            try:
                root = tk.Tk()
                root.withdraw()
                root.attributes('-topmost', True)
                root.after(3000, root.destroy)
                messagebox.showinfo("Сброс", "⚠️ APP ID уже является стандартным!")
                root.destroy()
            except:
                pass
        threading.Thread(target=notify, daemon=True).start()
        return
    
    old_id = CLIENT_ID
    CLIENT_ID = DEFAULT_CLIENT_ID
    
    def notify():
        try:
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            root.after(3000, root.destroy)
            messagebox.showinfo("Сброс", f"✅ APP ID сброшен до стандартного!\nСтарый: {old_id}\nНовый: {DEFAULT_CLIENT_ID}\n\n🔄 Перезапускаю RPC...")
            root.destroy()
        except:
            pass
    threading.Thread(target=notify, daemon=True).start()
    
    # Перезапускаем мониторинг
    restart_monitor()

def restart_monitor():
    """Перезапускает мониторинг (закрывает и открывает RPC)"""
    global rpc, rpc_connected, game_detected, start_time, last_status, game_focused, game_notified
    
    # Закрываем старый RPC
    try:
        if rpc:
            rpc.close()
    except:
        pass
    rpc = None
    rpc_connected = False
    game_detected = False
    start_time = None
    last_status = None
    game_focused = False
    game_notified = False
    
    refresh_menu()
    
    # Показываем уведомление о переподключении
    show_reconnect_notification()
    
    # Проверяем, запущена ли игра, и если да — подключаем RPC
    time.sleep(0.5)
    if is_game_running():
        game_detected = True
        start_time = int(time.time())
        connect_rpc()
        if not game_notified:
            show_game_notification()
            game_notified = True
        refresh_menu()

# ========== АВТОЗАГРУЗКА ==========

AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")
AUTOSTART_FILE = os.path.join(AUTOSTART_DIR, "cfg-rpc.desktop")

def _app_path():
    """Команда запуска приложения для автозагрузки (AppImage или скрипт)."""
    if os.environ.get("APPIMAGE"):
        return f'"{os.environ["APPIMAGE"]}"'
    script = os.path.abspath(sys.argv[0])
    if script.endswith((".py", ".pyw")):
        return f"{sys.executable} {script}"
    return f'"{script}"'

def is_autostart_enabled():
    return os.path.exists(AUTOSTART_FILE)

def set_autostart(enabled):
    """Включает/выключает автозагрузку при входе в систему."""
    if enabled:
        os.makedirs(AUTOSTART_DIR, exist_ok=True)
        with open(AUTOSTART_FILE, "w", encoding="utf-8") as f:
            f.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=CFG RPC\n"
                "Comment=Discord Rich Presence для Camp Forest Green\n"
                f'Exec={_app_path()}\n'
                "Icon=cfg-rpc\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n"
            )
    else:
        try:
            os.remove(AUTOSTART_FILE)
        except FileNotFoundError:
            pass

def toggle_autostart(icon=None, item=None):
    set_autostart(not is_autostart_enabled())
    refresh_menu()

def autostart_label():
    return ("☑️ " if is_autostart_enabled() else "☐ ") + "Автозагрузка"

# ========== КОНТЕКСТНОЕ МЕНЮ ==========

def on_quit(icon, item):
    """Выход из программы"""
    global running, rpc
    running = False
    try:
        if rpc:
            rpc.close()
    except:
        pass
    rpc = None
    icon.stop()
    os._exit(0)

def on_settings(icon, item):
    """Настройки (изменение CLIENT_ID)"""
    show_settings_dialog()

def on_reset_id(icon, item):
    """Сброс APP ID до стандартного"""
    reset_client_id()

def on_restart(icon, item):
    """Перезапустить мониторинг"""
    restart_monitor()

def on_reconnect_rpc(icon, item):
    """Принудительно переподключить RPC"""
    restart_monitor()

def create_tray_menu():
    """Создаёт контекстное меню для трея"""
    line1, line2 = get_status_text()
    
    menu = (
        pystray.MenuItem(line1, None, enabled=False),
        pystray.MenuItem(line2, None, enabled=False),
        pystray.MenuItem("—", None, enabled=False),
        pystray.MenuItem("🔄 Перезапустить мониторинг", on_restart),
        pystray.MenuItem("🔁 Переподключить RPC", on_reconnect_rpc),
        pystray.MenuItem("⚙️ Настройки", on_settings),
        pystray.MenuItem("↩️ Сбросить APP ID", on_reset_id),
        pystray.MenuItem(autostart_label(), toggle_autostart),
        pystray.MenuItem("❌ Выход", on_quit)
    )
    return menu

def run_tray():
    """Запускает иконку в трее"""
    global tray_icon
    icon = create_icon()
    menu = create_tray_menu()
    tray_icon = pystray.Icon("CFG_RPC", icon, "CFG RPC", menu)
    _install_menu_and_tooltip(tray_icon)
    tray_icon.run()

# ========== ПКМ-МЕНЮ И ПОДСКАЗКА (X11-бэкенд pystray их не поддерживает) ==========

_gui_queue = queue.Queue()
_tk_root = None
_tooltip = None
_tooltip_label = None
_hovering = False

def _install_menu_and_tooltip(icon):
    """Добавляет обработку ПКМ и наведения на окно иконки трея."""
    if not hasattr(icon, "_window") or not hasattr(icon, "_message_handlers"):
        return
    if XlibX is None:
        return
    icon._window.change_attributes(event_mask=
        XlibX.ExposureMask | XlibX.StructureNotifyMask |
        XlibX.ButtonPressMask | XlibX.EnterWindowMask | XlibX.LeaveWindowMask)
    icon._message_handlers[XlibX.ButtonPress] = _on_tray_button
    icon._message_handlers[XlibX.EnterNotify] = _on_tray_enter
    icon._message_handlers[XlibX.LeaveNotify] = _on_tray_leave

def _on_tray_button(event):
    if event.detail in (1, 3):  # левая и правая кнопка
        _gui_queue.put("menu")

def _on_tray_enter(event):
    global _hovering
    _hovering = True
    _gui_queue.put(_schedule_tooltip)

def _on_tray_leave(event):
    global _hovering
    _hovering = False
    _gui_queue.put(_destroy_tooltip)

def _schedule_tooltip():
    """GUI-поток: показать подсказку через 500 мс, если курсор всё ещё над иконкой."""
    if _tk_root is not None:
        _tk_root.after(500, _create_tooltip)

def _tooltip_text():
    line1, line2 = get_status_text()
    return f"{line1}\n{line2}"

def _screen_bounds(x, y):
    """Границы монитора, на котором находится точка (x, y). По умолчанию весь экран."""
    sw, sh = _tk_root.winfo_screenwidth(), _tk_root.winfo_screenheight()
    best = (0, 0, sw, sh)
    try:
        out = subprocess.check_output(["xrandr", "--listmonitors"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", line)
            if not m:
                continue
            mw, mh, mx, my = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
            if mx <= x < mx + mw and my <= y < my + mh:
                best = (mx, my, mw, mh)
                break
    except Exception:
        pass
    return best

def _create_tooltip():
    global _tooltip, _tooltip_label
    if not _hovering or _tooltip is not None or _tk_root is None:
        return
    try:
        tip = tk.Toplevel(_tk_root)
        tip.overrideredirect(True)
        tip.attributes('-topmost', True)
        _tooltip_label = tk.Label(tip, text=_tooltip_text(), justify=tk.LEFT, bg="#2b2b2b",
                                  fg="white", padx=8, pady=4, font=("Arial", 9))
        _tooltip_label.pack()
        tip.update_idletasks()
        x, y = tip.winfo_pointerxy()
        w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
        sx, sy, sw, sh = _screen_bounds(x, y)
        # Снизу справа от курсора, если влезает; иначе поднимаем над курсором/иконкой
        px = x + 14 if x + 14 + w <= sx + sw else x - w - 14
        py = y + 14 if y + 14 + h <= sy + sh else y - h - 14
        px = max(sx, min(px, sx + sw - w))
        py = max(sy, min(py, sy + sh - h))
        tip.geometry(f"+{px}+{py}")
        _tooltip = tip
        _tk_root.after(1000, _tick_tooltip)
    except Exception:
        _tooltip = None

def _tick_tooltip():
    """GUI-поток: обновляет текст подсказки (таймер игры и т.п.)."""
    if _tooltip is None:
        return
    try:
        if _tooltip_label is not None:
            _tooltip_label.config(text=_tooltip_text())
        _tk_root.after(500, _tick_tooltip)
    except Exception:
        pass

def _destroy_tooltip():
    """GUI-поток: закрывает подсказку."""
    global _tooltip, _tooltip_label
    tip, _tooltip = _tooltip, None
    _tooltip_label = None
    if tip is not None:
        try:
            tip.destroy()
        except Exception:
            pass

def _show_popup_menu():
    """GUI-поток: показывает меню у курсора."""
    global _hovering
    _hovering = False
    _destroy_tooltip()
    menu = tk.Menu(_tk_root, tearoff=0)
    menu.add_command(label="🔄 Перезапустить мониторинг", command=lambda: threading.Thread(target=restart_monitor, daemon=True).start())
    menu.add_command(label="⚙️ Настройки", command=show_settings_dialog)
    menu.add_command(label="↩️ Сбросить APP ID", command=reset_client_id)
    menu.add_command(label=autostart_label(), command=toggle_autostart)
    menu.add_separator()
    menu.add_command(label="❌ Выход", command=lambda: on_quit(tray_icon, None))
    x, y = _tk_root.winfo_pointerxy()
    menu.update_idletasks()
    w, h = menu.winfo_reqwidth(), menu.winfo_reqheight()
    sx, sy, sw, sh = _screen_bounds(x, y)
    # Меню открывается вправо-вниз от курсора; у краёв монитора сдвигаем внутрь
    px = x if x + w <= sx + sw else x - w
    py = y if y + h <= sy + sh else y - h
    px = max(sx, min(px, sx + sw - w))
    py = max(sy, min(py, sy + sh - h))
    menu.tk_popup(px, py)

def _gui_loop():
    """Скрытое tk-окно, которое показывает ПКМ-меню и подсказки."""
    global _tk_root
    _tk_root = tk.Tk()
    _tk_root.withdraw()
    def poll():
        try:
            while True:
                item = _gui_queue.get_nowait()
                if callable(item):
                    item()
                elif item == "menu":
                    _show_popup_menu()
        except queue.Empty:
            pass
        _tk_root.after(150, poll)
    _tk_root.after(150, poll)
    _tk_root.mainloop()

# ========== МОНИТОРИНГ ФОНА ==========

def monitor_loop():
    """Основной цикл мониторинга игры"""
    global game_detected, start_time, last_status, last_update_time, rpc, rpc_connected, game_focused, game_notified
    
    show_startup_notification()
    refresh_menu()
    
    while running:
        try:
            game_running = is_game_running()
            
            if game_running and not game_detected:
                game_detected = True
                start_time = int(time.time())
                last_status = None
                game_focused = True
                game_notified = False
                ensure_rpc()
                
                if not game_notified:
                    show_game_notification()
                    game_notified = True
                
                refresh_menu()
            
            elif game_running and game_detected:
                focused = is_game_focused()
                game_focused = focused
                current_status = "playing" if focused else "idle"
                
                # Переподключаемся, если Discord закрыли/перезапустили
                if not rpc_connected:
                    ensure_rpc()
                    last_status = None
                
                # Статус шлём при смене и периодически (keepalive + восстановление
                # после переподключения, чтобы Discord не остался без активности)
                now = time.time()
                if rpc_connected and (current_status != last_status or now - last_update_time >= KEEPALIVE_INTERVAL):
                    if update_status(current_status, start_time):
                        last_status = current_status
                        last_update_time = now
                refresh_menu()
            
            elif not game_running and game_detected:
                game_detected = False
                start_time = None
                last_status = None
                game_focused = False
                game_notified = False
                
                drop_rpc()
                refresh_menu()
            
            time.sleep(2)
        except Exception as e:
            time.sleep(2)

# ========== БЛОКИРОВКА ВТОРОГО ЭКЗЕМПЛЯРА ==========

_single_instance_file = None

def acquire_single_instance():
    """Не даёт запустить две копии одновременно (иначе статусы дерутся)."""
    global _single_instance_file
    path = os.path.join(tempfile.gettempdir(), f"cfg-rpc-{os.getuid()}.lock")
    # Режим "a": не обрезаем файл, пока не получили блокировку
    f = None
    try:
        f = open(path, "a")
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.seek(0)
        f.truncate()
        f.write(str(os.getpid()))
        f.flush()
        _single_instance_file = f
        return True
    except (OSError, IOError):
        if f is not None:
            f.close()
        return False

# ========== ЗАПУСК ==========

def main():
    """Главная функция"""
    global tray_icon, monitor_thread
    
    if not acquire_single_instance():
        print("CFG RPC уже запущен - второй экземпляр не нужен.")
        return
    
    monitor_thread = threading.Thread(target=monitor_loop, daemon=True)
    monitor_thread.start()
    
    threading.Thread(target=_gui_loop, daemon=True).start()
    run_tray()

if __name__ == "__main__":
    main()
