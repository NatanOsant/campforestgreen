import os
import sys
import time
import psutil
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog
from pypresence import Presence
import pystray
from PIL import Image, ImageDraw
import win32gui
import win32con
import win32api
import ctypes

# ========== НАСТРОЙКИ ==========
DEFAULT_CLIENT_ID = "1535240950299885578"
CLIENT_ID = DEFAULT_CLIENT_ID
GAME_PROCESS = "SummerCamp-Win64-Shipping.exe"

# Глобальные переменные
rpc = None
start_time = None
last_status = None
running = True
game_detected = False
tray_icon = None
rpc_connected = False
game_focused = False
game_notified = False
monitor_thread = None
restart_requested = False

# ========== ФУНКЦИИ ==========

def create_icon():
    """Создаёт иконку для трея"""
    try:
        return Image.open("C:\\Users\\ghotamnoob\\Downloads\\f1dfa185-ec85-4886-9532-74acd16e47cb.png")
    except:
        img = Image.new('RGB', (64, 64), color=(200, 50, 50))
        d = ImageDraw.Draw(img)
        d.text((10, 20), "CFG", fill=(255, 255, 255))
        return img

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
        return f"📡 RPC: {rpc_status}", f"🟡 Свёрнуто | {get_elapsed_time()}"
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
    """Обновляет контекстное меню"""
    global tray_icon
    if tray_icon:
        tray_icon.menu = create_tray_menu()
        update_tray_title()

def is_game_running():
    """Проверяет, запущен ли процесс игры"""
    for proc in psutil.process_iter(['name']):
        try:
            if proc.info['name'] and GAME_PROCESS.lower() in proc.info['name'].lower():
                return True
        except:
            continue
    return False

def is_game_focused():
    """Проверяет, в фокусе ли окно игры"""
    try:
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        return any(x in title for x in ["Camp Forest", "Forest Green", "SummerCamp"])
    except:
        return False

def update_status(status, start_time_val):
    """Обновляет Rich Presence статус"""
    global rpc
    try:
        if status == "playing":
            rpc.update(
                state="В игре",
                large_image="game_icon",
                large_text="Camp Forest Green",
                start=start_time_val
            )
        else:
            rpc.update(
                state="Свёрнуто",
                large_image="game_icon",
                small_image="cfg_pause_03",
                large_text="Camp Forest Green",
                start=start_time_val
            )
        return True
    except:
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
        pystray.MenuItem("❌ Выход", on_quit)
    )
    return menu

def run_tray():
    """Запускает иконку в трее"""
    global tray_icon
    icon = create_icon()
    menu = create_tray_menu()
    tray_icon = pystray.Icon("CFG_RPC", icon, "CFG RPC", menu)
    tray_icon.run()

# ========== МОНИТОРИНГ ФОНА ==========

def monitor_loop():
    """Основной цикл мониторинга игры"""
    global game_detected, start_time, last_status, rpc, rpc_connected, game_focused, game_notified
    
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
                connect_rpc()
                
                if not game_notified:
                    show_game_notification()
                    game_notified = True
                
                refresh_menu()
            
            elif game_running and game_detected:
                focused = is_game_focused()
                game_focused = focused
                current_status = "playing" if focused else "idle"
                
                if current_status != last_status and rpc and rpc_connected:
                    update_status(current_status, start_time)
                    last_status = current_status
                    refresh_menu()
                else:
                    refresh_menu()
            
            elif not game_running and game_detected:
                game_detected = False
                start_time = None
                last_status = None
                game_focused = False
                game_notified = False
                
                try:
                    if rpc:
                        rpc.close()
                except:
                    pass
                rpc = None
                rpc_connected = False
                refresh_menu()
            
            time.sleep(2)
        except Exception as e:
            time.sleep(2)

# ========== ЗАПУСК ==========

def main():
    """Главная функция"""
    global tray_icon, monitor_thread
    
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
        except:
            pass
    
    monitor_thread = threading.Thread(target=monitor_loop, daemon=True)
    monitor_thread.start()
    
    run_tray()

if __name__ == "__main__":
    main()