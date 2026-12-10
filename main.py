import os
import re
import sys
import time
import json
import queue
import tempfile
import threading
import subprocess
import urllib.request
import urllib.error
from playwright.sync_api import sync_playwright
from version import APP_VERSION, GITHUB_REPO

def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

def create_desktop_shortcut():
    """Tự động tạo Shortcut ngoài Desktop nếu chưa có."""
    if not getattr(sys, 'frozen', False):
        return # Không chạy khi đang dev

    exe_path = sys.executable
    desktop = os.path.join(os.environ['USERPROFILE'], 'Desktop')
    shortcut_path = os.path.join(desktop, 'BPAutoGachNo.lnk')

    if not os.path.exists(shortcut_path):
        try:
            ps_script = f'$s=(New-Object -COM WScript.Shell).CreateShortcut("{shortcut_path}");$s.TargetPath="{exe_path}";$s.Save()'
            subprocess.run(['powershell', '-Command', ps_script], capture_output=True)
            print(">>> Da tao Shortcut ngoai Desktop.")
        except:
            pass

def find_chrome_executable():
    # Thá»© tá»± Æ°u tiÃªn: 
    # 1. ThÆ° má»¥c chá»©a file EXE (nhiá»u khi pw-browser náº±m ngoÃ i)
    # 2. ThÆ° má»¥c resource_path (khi dev hoáº·c náº¿u add-data)
    
    app_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.abspath(".")
    
    search_roots = [
        os.path.join(app_dir, "pw-browser"),
        resource_path("pw-browser"),
        app_dir,
        resource_path(".")
    ]
    
    for root_dir in search_roots:
        if not os.path.exists(root_dir): continue
        for root, dirs, files in os.walk(root_dir):
            if "chrome.exe" in files:
                exe_path = os.path.join(root, "chrome.exe")
                if "headless_shell" in exe_path: continue
                return exe_path
    return None

def parse_version(ver_str):
    """Chuyển chuỗi version (vd 'v1.1.3.2') thành tuple số nguyên để so sánh."""
    nums = re.findall(r"\d+", str(ver_str))
    return tuple(int(n) for n in nums) if nums else (0,)


def fetch_latest_release():
    """Kiểm tra bản phát hành mới nhất trên GitHub Releases."""
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"BPAutoGachNo/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            release = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {
                "ok": True,
                "has_update": False,
                "no_release": True,
                "current_version": APP_VERSION,
            }
        return {"ok": False, "error": f"HTTP {e.code}", "current_version": APP_VERSION}
    except Exception as e:
        return {"ok": False, "error": str(e), "current_version": APP_VERSION}

    tag_name = release.get("tag_name") or ""
    latest_version = tag_name.lstrip("vV").strip()
    assets = release.get("assets") or []

    setup_asset = None
    for asset in assets:
        name = asset.get("name", "")
        if name.lower().startswith("bpautogachno_setup") and name.lower().endswith(".exe"):
            setup_asset = asset
            break
    if not setup_asset:
        for asset in assets:
            if asset.get("name", "").lower().endswith(".exe"):
                setup_asset = asset
                break

    has_update = (
        bool(latest_version)
        and parse_version(latest_version) > parse_version(APP_VERSION)
        and setup_asset is not None
    )

    return {
        "ok": True,
        "has_update": has_update,
        "current_version": APP_VERSION,
        "latest_version": latest_version or APP_VERSION,
        "release_notes": (release.get("body") or "").strip(),
        "html_url": release.get("html_url") or "",
        "asset_name": setup_asset.get("name") if setup_asset else "",
        "asset_size": setup_asset.get("size", 0) if setup_asset else 0,
        "download_url": setup_asset.get("browser_download_url") if setup_asset else "",
    }


def download_installer(download_url, asset_name, expected_size, latest_version, ui_queue, update_state):
    """Tải bộ cài đặt mới từ GitHub Releases về thư mục tạm và báo tiến độ."""
    update_dir = os.path.join(tempfile.gettempdir(), "BPAutoGachNo_Update")
    os.makedirs(update_dir, exist_ok=True)
    dest_path = os.path.join(update_dir, asset_name or f"BPAutoGachNo_Setup_v{latest_version}.exe")

    req = urllib.request.Request(
        download_url,
        headers={"User-Agent": f"BPAutoGachNo/{APP_VERSION}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            total = int(resp.headers.get("Content-Length") or expected_size or 0)
            downloaded = 0
            last_reported_pct = -1
            with open(dest_path, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct != last_reported_pct and (pct % 2 == 0 or pct == 100):
                            last_reported_pct = pct
                            ui_queue.put({
                                "type": "update_progress",
                                "percent": pct,
                                "downloaded_mb": round(downloaded / (1024 * 1024), 1),
                                "total_mb": round(total / (1024 * 1024), 1),
                            })

        if not os.path.exists(dest_path) or os.path.getsize(dest_path) == 0:
            raise RuntimeError("File tai ve bi rong.")
        if expected_size and os.path.getsize(dest_path) != expected_size:
            raise RuntimeError("File tai ve chua day du dung luong.")

        ui_queue.put({
            "type": "update_ready",
            "path": dest_path,
            "version": latest_version,
        })
    except Exception as e:
        update_state["is_updating"] = False
        ui_queue.put({"type": "update_error", "message": str(e)})


def launch_installer_and_exit(installer_path):
    """Tạo script chạy bộ cài sau khi app hiện tại thoát hẳn để tránh khóa file."""
    update_dir = os.path.dirname(installer_path)
    bat_path = os.path.join(update_dir, "apply_update.bat")

    dir_arg = ""
    if getattr(sys, "frozen", False):
        app_dir = os.path.dirname(sys.executable)
        dir_arg = f' /DIR="{app_dir}"'

    bat_content = (
        "@echo off\n"
        "timeout /t 2 /nobreak >nul\n"
        f'start "" "{installer_path}" /SILENT /NORESTART{dir_arg}\n'
    )
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write(bat_content)

    creation_flags = (
        getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    subprocess.Popen(["cmd", "/c", bat_path], creationflags=creation_flags)


def start_gui():
    # Tao Shortcut ngay khi mo
    create_desktop_shortcut()

    task_queue = queue.Queue()
    ui_queue = queue.Queue()
    state = {"running": True, "latest_release": None, "is_updating": False}
    chrome_exe = find_chrome_executable()

    # Tháº¿t láº­p biáº¿n mÃ´i trÆ°á»ng cho Playwright tÃ¬m trÃ¬nh duyá»‡t
    app_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.abspath(".")
    if os.path.exists(os.path.join(app_dir, "pw-browser")):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(app_dir, "pw-browser")

    with sync_playwright() as p:
        print(f">>> [1] Khoi dong Playwright (Chrome: {chrome_exe})...")
        try:
            if chrome_exe:
                browser = p.chromium.launch(headless=False, executable_path=chrome_exe, args=["--start-maximized"])
            else:
                browser = p.chromium.launch(headless=False, args=["--start-maximized"])
        except Exception as e:
            print(f">>> [!] Loi launch: {e}")
            # Fallback cuá»‘i cÃ¹ng
            try:
                browser = p.chromium.launch(headless=False, args=["--start-maximized"])
            except:
                # Náº¿u váº«n lá»—i thÃ¬ chá»‹u
                raise e

        # Context riêng cho GUI
        gui_context = browser.new_context(no_viewport=True)
        tab1 = gui_context.new_page()

        def ui_log(msg, color='#555'):
            try:
                tab1.evaluate("(args) => updateStatus(args.m, args.c)", {"m": msg, "c": color})
            except: pass

        def handle_start_click(email, password, data_list):
            task_queue.put({"email": email, "password": password, "data_list": data_list})
            return True

        def check_update_async(manual=False):
            def _worker():
                info = fetch_latest_release()
                if info.get("ok") and info.get("has_update"):
                    state["latest_release"] = info
                ui_queue.put({"type": "update_status", "manual": manual, "data": info})
            threading.Thread(target=_worker, daemon=True).start()
            return True

        def handle_get_app_info():
            return {
                "version": APP_VERSION,
                "repo": GITHUB_REPO,
                "is_frozen": getattr(sys, "frozen", False),
            }

        def handle_check_update():
            return check_update_async(manual=True)

        def handle_install_update():
            if state["is_updating"]:
                return False
            rel = state.get("latest_release")
            if not rel or not rel.get("download_url"):
                ui_queue.put({"type": "update_error", "message": "Khong tim thay link tai ban cap nhat."})
                return False
            state["is_updating"] = True
            ui_queue.put({"type": "update_progress", "percent": 0, "downloaded_mb": 0, "total_mb": 0})
            threading.Thread(
                target=download_installer,
                args=(
                    rel["download_url"],
                    rel.get("asset_name", ""),
                    rel.get("asset_size", 0),
                    rel.get("latest_version", ""),
                    ui_queue,
                    state,
                ),
                daemon=True,
            ).start()
            return True

        tab1.expose_function("py_start_automation", handle_start_click)
        tab1.expose_function("py_get_app_info", handle_get_app_info)
        tab1.expose_function("py_check_update", handle_check_update)
        tab1.expose_function("py_install_update", handle_install_update)
        html_url = "file://" + resource_path("app_ui.html").replace("\\", "/")
        tab1.goto(html_url)

        browser.on("disconnected", lambda: state.update(running=False))
        check_update_async(manual=False)

        while state["running"]:
            while True:
                try:
                    evt = ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    tab1.evaluate("(evt) => window.onPyUpdateEvent && window.onPyUpdateEvent(evt)", evt)
                except Exception:
                    pass
                if evt.get("type") == "update_ready":
                    launch_installer_and_exit(evt["path"])
                    state["running"] = False
                    break

            if not state["running"]:
                break
            try:
                task = task_queue.get_nowait()
                email, password, data_list = task["email"], task["password"], task["data_list"]

                ui_log(f"Dang khoi dong phien lam viec moi...")
                
                # Tạo Context MỚI hoàn toàn cho mỗi lần chạy (Incognito)
                auto_context = browser.new_context(no_viewport=True)
                tab2 = auto_context.new_page()
                
                try:
                    tab2.goto("https://qlvh.khaservice.com.vn/login", timeout=60000)
                    tab2.locator("//input[@name='email']").fill(str(email))
                    tab2.locator("//input[@name='password']").fill(str(password))
                    tab2.locator("//button[@type='submit']").click()

                    tab2.wait_for_selector("//a[@href='/fee-reports']", timeout=30000)
                    tab2.wait_for_timeout(2000)
                    tab2.locator("//a[@href='/fee-reports']").click()
                    tab2.wait_for_timeout(2000)
                    tab2.wait_for_load_state("networkidle")

                    for idx, row in enumerate(data_list):
                        canho, thang = str(row[0]), str(row[1])
                        ui_log(f"Dang xu ly {idx+1}/{len(data_list)}: {canho}")

                        try:
                            # 1. Chọn kỳ báo phí
                            tab2.locator("//*[@id='root']/div[2]/main/div/div/div[1]/div/span/div/div[2]/div/button[2]").click()
                            tab2.wait_for_selector("//*[@placeholder='MM/YYYY']", timeout=5000)
                            tab2.locator("//*[@placeholder='MM/YYYY']").fill(thang)
                            tab2.keyboard.press("Escape")
                            tab2.wait_for_timeout(500)

                            # 2. Tìm kiếm căn hộ
                            tab2.locator("//*[@id='input-search-list-style1']").fill(canho)
                            tab2.wait_for_timeout(1500)

                            # 3. Mở chi tiết
                            icon_view = tab2.locator("//*[@data-testid='VisibilityOutlinedIcon']").nth(1)
                            icon_view.wait_for(state="visible", timeout=5000)
                            icon_view.click()

                            # --- LOGIC KIỂM TRA TRẠNG THÁI TRONG CHI TIẾT ---
                            dropdown_xpath = "//*[@id='simple-tabpanel-0']/div/div/div/form/div[2]/div[3]/div[2]/div"
                            tab2.wait_for_selector(dropdown_xpath, timeout=10000)
                            dropdown = tab2.locator(dropdown_xpath)

                            # Đợi thông minh: Nếu thấy "Đã thanh toán" thì chờ 1.5s xem có đổi không.
                            # Nếu là trạng thái khác (Chưa thanh toán...) thì chạy tiếp luôn.
                            for _ in range(8):  # 8 * 200ms = 1.6s
                                current_status = dropdown.inner_text().strip()
                                if "Đã thanh toán" not in current_status:
                                    break
                                tab2.wait_for_timeout(200)

                            current_status = dropdown.inner_text().strip()
                            if "Đã thanh toán" in current_status:
                                ui_log(f"   [~] {canho}: Da thanh toan tu truoc. Khong Luu. Chuyen tiep.", "orange")
                                tab2.locator("//*[@data-testid='ArrowBackIosNewIcon']").click()
                                continue


                            option_da_thanh_toan_xpath = "//li[@data-value='1']"
                            
                            max_retries = 3
                            success = False
                            for i in range(max_retries):
                                dropdown.click()
                                option_target = tab2.locator(option_da_thanh_toan_xpath)
                                option_target.wait_for(state="visible", timeout=3000)
                                option_target.click(force=True)

                                tab2.wait_for_timeout(1000)
                                if "Đã thanh toán" in dropdown.inner_text():
                                    success = True
                                    break
                                else:
                                    ui_log(f"   -> Thu lai lan {i+2} cho {canho}...", "orange")

                            if success:
                                tab2.locator("//*[@data-testid='SaveOutlinedIcon']").click()
                                tab2.wait_for_timeout(2000)
                                ui_log(f"   [+] {canho}: Thanh cong", "#108042")
                            else:
                                ui_log(f"   [!] {canho}: Khong the chon trang thái", "red")

                            tab2.locator("//*[@data-testid='ArrowBackIosNewIcon']").click()

                        except Exception as e:
                            print(f"Loi tai {canho}: {e}")
                            ui_log(f"   [!] Loi tai {canho}", "red")
                            try: tab2.locator("//*[@data-testid='ArrowBackIosNewIcon']").click()
                            except: pass

                        tab2.locator("//*[@id='input-search-list-style1']").fill("")
                        tab2.wait_for_timeout(500)

                    ui_log("✅ DA HOAN TAT!", "#108042")
                except Exception as e:
                    ui_log(f"Loi: {str(e)}", "red")
                finally:
                    # Tắt toàn bộ phiên làm việc automation ngay sau khi xong
                    try: tab2.close()
                    except: pass
                    try: auto_context.close()
                    except: pass
            except queue.Empty: pass

            try: tab1.wait_for_timeout(100)
            except: break

if __name__ == "__main__":
    start_gui()
