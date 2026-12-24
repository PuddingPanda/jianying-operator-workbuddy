# -*- coding: utf-8 -*-
"""Windows-only JianyingPro UI automation primitives.

JianyingPro's QML tree exposes almost no UIA children; therefore this module
uses top-level window handles + relative coordinates + screenshots, with UIA
only for native Win32 dialogs (folder picker).
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .models import OperatorError, now_iso
from .resources import find_jianying_exe

IS_WINDOWS = __import__("os").name == "nt"

if IS_WINDOWS:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass

user32 = ctypes.WinDLL("user32", use_last_error=True) if IS_WINDOWS else None
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if IS_WINDOWS else None

SW_MAXIMIZE = 3
SW_RESTORE = 9
WM_CLOSE = 0x0010
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

VK = {
    "ctrl": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "enter": 0x0D,
    "esc": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "delete": 0x2E,
    "f4": 0x73,
    "f5": 0x74,
    "home": 0x24,
    "end": 0x23,
    "left": 0x25,
    "right": 0x27,
}


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise OperatorError("CAPABILITY_MISSING", "剪映 UI 自动化仅支持 Windows 本机")


def enable_dpi_awareness() -> None:
    if IS_WINDOWS:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            pass


def enum_windows(visible_only: bool = True) -> List[Dict[str, Any]]:
    _require_windows()
    out: List[Dict[str, Any]] = []
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd: int, _lparam: int) -> bool:
        try:
            if visible_only and not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append({
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title_buf.value,
                "class_name": class_buf.value,
                "left": int(rect.left),
                "top": int(rect.top),
                "right": int(rect.right),
                "bottom": int(rect.bottom),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
                "visible": bool(user32.IsWindowVisible(hwnd)),
            })
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(callback, 0)
    return out


def is_window(hwnd: int) -> bool:
    _require_windows()
    return bool(user32.IsWindow(hwnd))


def get_window_rect(hwnd: int) -> Dict[str, int]:
    _require_windows()
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OperatorError("UI_AUTOMATION_FAILED", f"GetWindowRect 失败：{hwnd}")
    return {
        "left": int(rect.left), "top": int(rect.top), "right": int(rect.right), "bottom": int(rect.bottom),
        "width": int(rect.right - rect.left), "height": int(rect.bottom - rect.top),
    }


def _uia_class(hwnd: int) -> str:
    _ensure_com()
    try:
        import uiautomation as auto
        ctrl = auto.ControlFromHandle(hwnd)
        if ctrl is not None:
            return str(ctrl.ClassName or "")
    except Exception:  # noqa: BLE001
        pass
    return ""


def _ensure_com() -> None:
    """Initialize COM on the current daemon worker thread before UIA calls."""
    if not IS_WINDOWS:
        return
    tid = __import__("threading").get_ident()
    ready = globals().get("_COM_READY_THREADS")
    if ready is None:
        ready = set()
        globals()["_COM_READY_THREADS"] = ready
    if tid in ready:
        return
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.ole32.CoInitialize(None)
        except Exception:  # noqa: BLE001
            pass
    ready.add(tid)


def _has_locked_draft() -> bool:
    try:
        from .resources import find_draft_root
        root = find_draft_root()
        for d in root.iterdir():
            if d.is_dir() and (d / ".locked").exists():
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def _window_area(w: Dict[str, Any]) -> int:
    return max(0, int(w.get("width", 0))) * max(0, int(w.get("height", 0)))


def find_home_window() -> Optional[Dict[str, Any]]:
    candidates = []
    locked = None
    for w in enum_windows(visible_only=True):
        if w["title"] != "剪映专业版" or w["width"] < 1000 or w["height"] < 650:
            continue
        cls = _uia_class(w["hwnd"])
        if cls.startswith("HomePage"):
            w = dict(w, uia_class=cls)
            candidates.append(w)
        elif not cls:
            # UIA 不可用时用 .locked 兜底：没有草稿被锁定则视为首页。
            if locked is None:
                locked = _has_locked_draft()
            if not locked:
                w = dict(w, uia_class=cls)
                candidates.append(w)
    if not candidates:
        return None
    return max(candidates, key=_window_area)


def find_editor_window() -> Optional[Dict[str, Any]]:
    candidates = []
    locked = None
    for w in enum_windows(visible_only=True):
        if not w["title"].startswith("剪映专业版") or w["width"] < 1000 or w["height"] < 650:
            continue
        cls = _uia_class(w["hwnd"])
        if cls.startswith("HomePage"):
            continue
        if cls and not cls.startswith("MainWindow"):
            continue
        if not cls:
            if locked is None:
                locked = _has_locked_draft()
            if not locked:
                continue
        w = dict(w, uia_class=cls)
        candidates.append(w)
    if not candidates:
        return None
    return max(candidates, key=_window_area)


def find_windows_by_title(prefix: str, min_width: int = 200) -> List[Dict[str, Any]]:
    res = []
    for w in enum_windows(visible_only=True):
        if w["title"].startswith(prefix) and w["width"] >= min_width:
            res.append(w)
    return res


def find_export_window() -> Optional[Dict[str, Any]]:
    wins = find_windows_by_title("导出-", min_width=300)
    if not wins:
        return None
    return max(wins, key=_window_area)


def _force_foreground(hwnd: int) -> None:
    _require_windows()
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    fg_hwnd = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached: List[Tuple[int, int]] = []
    for tid in {fg_tid, target_tid}:
        if tid and tid != cur_tid:
            if user32.AttachThreadInput(cur_tid, tid, True):
                attached.append((cur_tid, tid))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        for a, b in attached:
            user32.AttachThreadInput(a, b, False)


def maximize_and_focus(hwnd: int) -> Dict[str, int]:
    _require_windows()
    user32.ShowWindow(hwnd, SW_MAXIMIZE)
    time.sleep(0.35)
    _force_foreground(hwnd)
    time.sleep(0.25)
    return get_window_rect(hwnd)


def dismiss_home_anomaly_dialog(home: Dict[str, Any]) -> bool:
    """12.1.0 cold-start may show a '草稿列表异常' modal whose 确认 button is cyan.

    Detect that cyan button by sampling the maximized home window, then click the
    adjacent '取消' button to dismiss the modal without opening the recovery help.
    Returns True when a modal was dismissed. Safe no-op on a normal home screen.
    """
    _require_windows()
    from PIL import ImageGrab

    rect = get_window_rect(home["hwnd"])
    screen = ImageGrab.grab(bbox=(rect["left"], rect["top"], rect["right"], rect["bottom"]))
    w, h = screen.size
    px = screen.getpixel((int(w * 0.523), int(h * 0.543)))
    if not (px[1] > 130 and px[2] > 130 and px[0] < 100):
        return False
    click_relative(home["hwnd"], 0.565, 0.543)
    time.sleep(0.9)
    return True


def dismiss_home_promo_dialog(home: Dict[str, Any]) -> bool:
    """Dismiss 12.1.0 cold-start membership promo via its '放弃福利' button.

    The gray button sits near the center-bottom of the modal; normal home pixels
    at that spot are near-black. Returns True when a promo was dismissed.
    """
    _require_windows()
    from PIL import ImageGrab

    rect = get_window_rect(home["hwnd"])
    screen = ImageGrab.grab(bbox=(rect["left"], rect["top"], rect["right"], rect["bottom"]))
    w, h = screen.size
    px = screen.getpixel((int(w * 0.533), int(h * 0.648)))
    if sum(px[:3]) / 3.0 < 35:
        return False
    click_relative(home["hwnd"], 0.5455, 0.6477)
    time.sleep(0.9)
    return True


def _key_event(vk: int, up: bool = False) -> None:
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP if up else 0, 0)


def send_hotkey(keys: Sequence[str]) -> None:
    _require_windows()
    vks = []
    for k in keys:
        key = k.lower()
        if key not in VK:
            if len(key) == 1 and key.isalnum():
                vks.append(ord(key.upper()))
                continue
            raise OperatorError("INVALID_ARGUMENT", f"未知按键：{k}")
        vks.append(VK[key])
    for vk in vks:
        _key_event(vk, False)
        time.sleep(0.03)
    for vk in reversed(vks):
        _key_event(vk, True)
        time.sleep(0.02)


def send_key(key: str) -> None:
    send_hotkey([key])


def _mouse_event(flag_down: int, flag_up: int, double: bool = False) -> None:
    user32.mouse_event(flag_down, 0, 0, 0, 0)
    time.sleep(0.05)
    user32.mouse_event(flag_up, 0, 0, 0, 0)
    if double:
        time.sleep(0.09)
        user32.mouse_event(flag_down, 0, 0, 0, 0)
        time.sleep(0.05)
        user32.mouse_event(flag_up, 0, 0, 0, 0)


def click_at(x: int, y: int, double: bool = False, right: bool = False) -> None:
    _require_windows()
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.08)
    if right:
        _mouse_event(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, double)
    else:
        _mouse_event(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, double)


def click_relative(hwnd: int, rx: float, ry: float, double: bool = False) -> Tuple[int, int]:
    rect = get_window_rect(hwnd)
    x = rect["left"] + int(round(rx * rect["width"]))
    y = rect["top"] + int(round(ry * rect["height"]))
    click_at(x, y, double=double)
    return x, y


def screenshot(path: Optional[Path] = None, bbox: Optional[Tuple[int, int, int, int]] = None) -> str:
    _require_windows()
    from PIL import ImageGrab

    img = ImageGrab.grab(bbox=bbox, all_screens=True) if bbox else ImageGrab.grab(all_screens=True)
    if path is None:
        path = Path.cwd() / f"screenshot_{int(time.time())}.png"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(path), "PNG")
    return str(path)


def _window_bbox(w: Dict[str, Any]) -> Tuple[int, int, int, int]:
    return (int(w["left"]), int(w["top"]), int(w["right"]), int(w["bottom"]))


def _wait_for(predicate, timeout: float, interval: float = 0.25):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = predicate()
            if last:
                return last
        except Exception:  # noqa: BLE001
            last = None
        time.sleep(interval)
    return last


def close_window(hwnd: int, timeout: float = 6.0, use_alt_f4: bool = True, evidence_path: Optional[Path] = None) -> bool:
    if not is_window(hwnd):
        return True
    if use_alt_f4:
        maximize_and_focus(hwnd)
        send_hotkey(["alt", "f4"])
    else:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_window(hwnd):
            return True
        time.sleep(0.25)
    if evidence_path:
        try:
            screenshot(evidence_path)
        except Exception:  # noqa: BLE001
            pass
    return not is_window(hwnd)


def wait_for_home(timeout: float = 25.0) -> Dict[str, Any]:
    w = _wait_for(find_home_window, timeout=timeout, interval=0.4)
    if not w:
        raise OperatorError("UI_AUTOMATION_FAILED", f"等待剪映首页超时（{timeout}s）", status="needs_gui")
    return w


def wait_for_editor(timeout: float = 20.0) -> Dict[str, Any]:
    w = _wait_for(find_editor_window, timeout=timeout, interval=0.4)
    if not w:
        raise OperatorError("UI_AUTOMATION_FAILED", f"等待剪映编辑器窗口超时（{timeout}s）", status="needs_gui")
    return w


def launch_home(exe_path: Optional[Path] = None) -> Dict[str, Any]:
    import subprocess

    exe = Path(exe_path) if exe_path else find_jianying_exe()
    if not exe.is_file():
        raise OperatorError("CAPABILITY_MISSING", f"找不到剪映可执行文件：{exe}")
    subprocess.Popen([str(exe)], cwd=str(exe.parent))
    home = wait_for_home(timeout=30.0)
    maximize_and_focus(home["hwnd"])
    time.sleep(1.5)
    home = find_home_window() or home
    if dismiss_home_anomaly_dialog(home):
        home = find_home_window() or home
        time.sleep(0.4)
    dismiss_home_promo_dialog(home)
    return find_home_window() or home


def restart_home(exe_path: Optional[Path] = None, evidence_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Close the idle home window and cold-start it, so the draft list refreshes."""
    if find_editor_window():
        raise OperatorError("PROJECT_LOCKED", "剪映编辑器中有草稿处于打开状态；请先关闭草稿再重载首页", status="needs_gui")
    home = find_home_window()
    if home:
        hwnd = home["hwnd"]
        close_window(hwnd, timeout=7.0, use_alt_f4=True, evidence_path=(evidence_dir / "home_close_timeout.png") if evidence_dir else None)
        # 如果 Alt+F4 没有关闭，尝试 WM_CLOSE。
        if is_window(hwnd):
            close_window(hwnd, timeout=4.0, use_alt_f4=False)
        if is_window(hwnd):
            raise OperatorError("UI_AUTOMATION_FAILED", "无法关闭剪映首页窗口", status="needs_gui")
        time.sleep(0.8)
    return launch_home(exe_path)


def _find_uia_folder_dialog(timeout: float = 6.0):
    _ensure_com()
    import uiautomation as auto

    # UIA FromHandle 比 GetRootControl().GetChildren() 可靠：#32770 模态窗
    # 在剪映子进程里可能不出现在桌面根控件的直接子节点中。
    def probe():
        for w in enum_windows(visible_only=True):
            title = w.get("title") or ""
            if w.get("class_name") == "#32770" and ("选择导出路径" in title or "选择文件夹" in title):
                try:
                    ctrl = auto.ControlFromHandle(w["hwnd"])
                    if ctrl is not None:
                        return ctrl
                except Exception:  # noqa: BLE001
                    continue
        return None

    dlg = _wait_for(probe, timeout=timeout, interval=0.25)
    return dlg


def _walk_uia(ctrl, max_depth: int = 8, max_nodes: int = 300):
    q = [(ctrl, 0)]
    seen = 0
    while q and seen < max_nodes:
        node, depth = q.pop(0)
        seen += 1
        yield node
        if depth >= max_depth:
            continue
        try:
            for child in node.GetChildren():
                q.append((child, depth + 1))
        except Exception:  # noqa: BLE001
            continue


def _click_uia_control(ctrl) -> None:
    try:
        r = ctrl.BoundingRectangle
        if r and r.width() > 0 and r.height() > 0:
            click_at(int(r.left + r.width() / 2), int(r.top + r.height() / 2))
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        ctrl.Click()
    except Exception:  # noqa: BLE001
        pass


def fill_folder_dialog(folder: Path, evidence_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Fill the native '请选择导出路径' folder picker."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    dlg = _find_uia_folder_dialog(timeout=6.0)
    if dlg is None:
        if evidence_dir:
            screenshot(evidence_dir / "folder_dialog_missing.png")
        raise OperatorError("UI_AUTOMATION_FAILED", "未找到「请选择导出路径」文件夹选择窗口", status="needs_gui")
    edits = []
    buttons = []
    for node in _walk_uia(dlg):
        try:
            ct = node.ControlTypeName
            if ct == "EditControl":
                edits.append(node)
            elif ct == "ButtonControl":
                buttons.append(node)
        except Exception:  # noqa: BLE001
            continue
    if evidence_dir:
        try:
            r = dlg.BoundingRectangle
            screenshot(evidence_dir / "folder_dialog.png", bbox=(int(r.left), int(r.top), int(r.right), int(r.bottom)))
        except Exception:  # noqa: BLE001
            pass
    # Prefer the top folder edit box (usually the widest or first EditControl).
    edit = None
    for e in edits:
        try:
            name = e.Name or ""
            auto_id = e.AutomationId or ""
            if "文件夹" in name or auto_id == "1152":
                edit = e
                break
        except Exception:  # noqa: BLE001
            continue
    if edit is None and edits:
        edit = edits[0]
    if edit is None:
        raise OperatorError("UI_AUTOMATION_FAILED", "文件夹选择窗口中找不到路径输入框", status="needs_gui")

    set_ok = False
    try:
        vp = edit.GetValuePattern()
        vp.SetValue(str(folder))
        set_ok = True
    except Exception:  # noqa: BLE001
        set_ok = False
    if not set_ok:
        try:
            _click_uia_control(edit)
            time.sleep(0.2)
            send_hotkey(["ctrl", "a"])
            send_hotkey(["ctrl", "a"])
            # 通过 UIA ValuePattern 失败时，使用 clipboard + Ctrl+V 避免输入法问题。
            import subprocess
            subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $env:JY_FOLDER_PATH"], env={**__import__("os").environ, "JY_FOLDER_PATH": str(folder)}, check=False)
            send_hotkey(["ctrl", "v"])
        except Exception as exc:  # noqa: BLE001
            raise OperatorError("UI_AUTOMATION_FAILED", f"无法填写导出路径：{exc}", status="needs_gui") from exc
    time.sleep(0.3)

    # Click the confirm button. Common labels across Windows versions.
    button = None
    for b in buttons:
        try:
            name = (b.Name or "").strip()
            if name in ("选择文件夹", "选择文件夹(F)", "确定", "选择文件夹(&S)", "Select Folder"):
                button = b
                break
        except Exception:  # noqa: BLE001
            continue
    if button is None:
        # Fallback: press Enter after committing the edit.
        send_key("enter")
    else:
        _click_uia_control(button)
    # Verify dialog closes.
    closed = _wait_for(lambda: _find_uia_folder_dialog(timeout=0.1) is None, timeout=6.0, interval=0.3)
    if not closed:
        if evidence_dir:
            try:
                screenshot(evidence_dir / "folder_dialog_not_closed.png")
            except Exception:  # noqa: BLE001
                pass
        raise OperatorError("UI_AUTOMATION_FAILED", "文件夹选择窗口未关闭（路径可能无效）", status="needs_gui")
    time.sleep(0.5)
    return {"folder": str(folder), "edit_name": getattr(edit, "Name", ""), "used_value_pattern": set_ok}


def open_draft_from_home(draft_name: str, evidence_dir: Path, exe_path: Optional[Path] = None) -> Dict[str, Any]:
    evidence_dir = Path(evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    if find_editor_window():
        raise OperatorError("PROJECT_LOCKED", "剪映已打开某个草稿；请先关闭后再打开新草稿", status="needs_gui")
    home = restart_home(exe_path=exe_path, evidence_dir=evidence_dir)
    hwnd = home["hwnd"]
    rect = maximize_and_focus(hwnd)
    time.sleep(1.0)
    home = find_home_window() or home
    dismissed = dismiss_home_anomaly_dialog(home)
    if dismissed:
        home = find_home_window() or home
        time.sleep(0.4)
    promo_dismissed = dismiss_home_promo_dialog(home)
    time.sleep(0.5)
    rect = get_window_rect(home["hwnd"])
    screenshot(evidence_dir / "home_before_open.png", bbox=_window_bbox(home))
    # 首页第一张本地草稿卡片（新建草稿按创建时间排在最前）。
    click_x, click_y = click_relative(home["hwnd"], 0.160, 0.603, double=True)
    editor = _wait_for(find_editor_window, timeout=20.0, interval=0.4)
    if not editor:
        screenshot(evidence_dir / "open_failed.png")
        raise OperatorError(
            "UI_AUTOMATION_FAILED",
            f"双击首页草稿卡片后未检测到剪映编辑器窗口（draft={draft_name}，点击位置 {click_x},{click_y}）",
            status="needs_gui",
        )
    maximize_and_focus(editor["hwnd"])
    time.sleep(1.4)
    editor = find_editor_window() or editor
    shot = screenshot(evidence_dir / "editor_opened.png", bbox=_window_bbox(editor))
    return {
        "draft_name": draft_name,
        "home_rect": rect,
        "anomaly_dialog_dismissed": dismissed,
        "promo_dialog_dismissed": promo_dismissed,
        "click": {"x": click_x, "y": click_y, "rx": 0.160, "ry": 0.603},
        "editor_window": find_editor_window() or editor,
        "evidence": [shot],
        "opened_at": now_iso(),
    }


def close_editor(evidence_dir: Optional[Path] = None, timeout: float = 12.0) -> Dict[str, Any]:
    editor = find_editor_window()
    if not editor:
        return {"closed": True, "already_closed": True}
    hwnd = editor["hwnd"]
    maximize_and_focus(hwnd)
    time.sleep(0.4)
    send_hotkey(["alt", "f4"])
    closed = _wait_for(lambda: find_editor_window() is None, timeout=timeout, interval=0.4)
    if not closed:
        if evidence_dir:
            try:
                screenshot(Path(evidence_dir) / "editor_close_timeout.png")
            except Exception:  # noqa: BLE001
                pass
        # try WM_CLOSE
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        closed = _wait_for(lambda: find_editor_window() is None, timeout=4.0, interval=0.4)
    if not closed:
        raise OperatorError("UI_AUTOMATION_FAILED", "剪映编辑器窗口未能关闭（可能存在未保存提示）", status="needs_gui")
    # 等待自动保存与 .locked 释放
    time.sleep(1.2)
    return {"closed": True, "at": now_iso()}


def _set_clipboard_text(text: str) -> None:
    import os
    import subprocess

    flags = 0x08000000 if os.name == "nt" else 0
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $env:JY_CLIP_TEXT"],
        env={**os.environ, "JY_CLIP_TEXT": text}, check=False,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
    )


def _get_clipboard_text() -> str:
    import os
    import subprocess

    flags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, creationflags=flags,
    )
    return (proc.stdout or "").replace("\r\n", "\n").strip()


def set_export_title(export_hwnd: int, title_stem: str, evidence_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Set the export dialog's 标题 text field to the project output filename stem.

    12.1.0 uses 标题 as the output filename (without extension). We verify by
    copying the field content back through the clipboard.
    """
    pos = click_relative(export_hwnd, 0.836, 0.139)
    time.sleep(0.3)
    send_hotkey(["ctrl", "a"])
    _set_clipboard_text(title_stem)
    send_hotkey(["ctrl", "v"])
    time.sleep(0.35)
    send_hotkey(["ctrl", "a"])
    sentinel = "__JY_CLIP_SENTINEL__"
    _set_clipboard_text(sentinel)
    send_hotkey(["ctrl", "c"])
    time.sleep(0.35)
    got = _get_clipboard_text()
    ok = got == title_stem
    if evidence_dir:
        try:
            screenshot(evidence_dir / "export_title_set.png", bbox=_window_bbox(find_export_window() or {"left": 0, "top": 0, "right": 640, "bottom": 720}))
        except Exception:  # noqa: BLE001
            pass
    if not ok:
        raise OperatorError(
            "UI_AUTOMATION_FAILED",
            f"无法设置导出文件名标题（期望 {title_stem!r}，实际读取 {got!r}）",
            status="needs_gui",
        )
    return {"title_stem": title_stem, "click": {"x": pos[0], "y": pos[1], "rx": 0.836, "ry": 0.139}, "verified": True}


def _click_export_path_field(export_hwnd: int) -> Tuple[int, int]:
    return click_relative(export_hwnd, 0.81, 0.19)


def _click_export_button(export_hwnd: int) -> Tuple[int, int]:
    return click_relative(export_hwnd, 0.797, 0.964)


def export_current_draft(
    draft_name: str,
    output_dir: Path,
    filename: str,
    *,
    overwrite: bool = False,
    confirmed_overwrite: bool = False,
    evidence_dir: Optional[Path] = None,
    timeout_s: float = 180.0,
    close_editor_after: bool = True,
) -> Dict[str, Any]:
    editor = find_editor_window()
    if not editor:
        raise OperatorError("NEEDS_GUI", "剪映编辑器未打开，无法导出", status="needs_gui")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir = Path(evidence_dir) if evidence_dir else output_dir / "_evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    target = output_dir / filename
    backup_existing: Optional[Path] = None
    if target.exists():
        if not (overwrite and confirmed_overwrite):
            raise OperatorError(
                "NEEDS_USER_ACTION",
                f"导出文件已存在：{target}。覆盖已有导出文件属于红线，必须取得用户明确同意（overwrite=true 且 confirmed_overwrite=true）",
                status="needs_user_action",
            )
        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup_existing = target.with_name(f"{target.stem}.overwrite-backup-{stamp}{target.suffix}")
        target.rename(backup_existing)

    maximize_and_focus(editor["hwnd"])
    time.sleep(0.5)
    send_hotkey(["ctrl", "e"])
    export_win = _wait_for(find_export_window, timeout=8.0, interval=0.3)
    if not export_win:
        screenshot(evidence_dir / "export_dialog_missing.png")
        raise OperatorError("UI_AUTOMATION_FAILED", "按 Ctrl+E 后未检测到导出窗口", status="needs_gui")
    expected_prefix = f"导出-{draft_name}"
    actual_title = export_win["title"]
    export_hwnd = export_win["hwnd"]
    # 等导出窗口完成淡入绘制，再截图与点击导出路径字段。
    time.sleep(0.9)
    screenshot(evidence_dir / "export_dialog.png", bbox=_window_bbox(export_win))
    if actual_title != expected_prefix:
        screenshot(evidence_dir / "export_wrong_draft.png", bbox=_window_bbox(export_win))
        if is_window(export_hwnd):
            user32.PostMessageW(export_hwnd, WM_CLOSE, 0, 0)
        raise OperatorError(
            "NEEDS_GUI",
            f"当前打开的剪映草稿不是目标草稿：导出窗口标题为 {actual_title!r}，期望 {expected_prefix!r}",
            status="needs_gui",
        )

    # 0) 设置导出文件名（剪映以「标题」作为输出文件名）
    title_info = set_export_title(export_hwnd, Path(filename).stem, evidence_dir=evidence_dir)
    time.sleep(0.3)

    # 1) 选择导出目录
    click_pos = _click_export_path_field(export_hwnd)
    dialog_info = fill_folder_dialog(output_dir, evidence_dir=evidence_dir)
    screenshot(evidence_dir / "export_path_set.png", bbox=_window_bbox(export_win))

    # 2) 点击导出
    export_click = _click_export_button(export_hwnd)
    started_at = now_iso()
    deadline = time.time() + timeout_s
    last_size = -1
    stable_since: Optional[float] = None
    while time.time() < deadline:
        if target.is_file():
            size = target.stat().st_size
            if size > 0 and size == last_size:
                if stable_since is None:
                    stable_since = time.time()
                elif time.time() - stable_since >= 1.6:
                    break
            else:
                last_size = size
                stable_since = None
        time.sleep(0.7)
    else:
        screenshot(evidence_dir / "export_timeout.png")
        raise OperatorError(
            "UI_AUTOMATION_FAILED",
            f"等待导出文件出现超时（{timeout_s}s）：{target}；可查看截图判断剪映是否弹出会员/错误对话框",
            status="needs_gui",
        )

    time.sleep(1.0)
    screenshot(evidence_dir / "export_success.png", bbox=_window_bbox(export_win))
    returned = {"status": "exported", "output_path": str(target), "filename": target.name, "size_bytes": target.stat().st_size, "backup_existing": str(backup_existing) if backup_existing else None, "started_at": started_at, "export_title": actual_title, "dialog": dialog_info, "title_set": title_info, "click_positions": {"path_field": list(click_pos), "export_button": list(export_click)}, "evidence": [str(evidence_dir / "export_dialog.png"), str(evidence_dir / "export_success.png")]}

    # 3) 关闭导出窗口（成功页）
    if is_window(export_hwnd):
        user32.PostMessageW(export_hwnd, WM_CLOSE, 0, 0)
        _wait_for(lambda: not is_window(export_hwnd), timeout=4.0, interval=0.25)
        time.sleep(0.4)

    if close_editor_after:
        close_res = close_editor(evidence_dir=evidence_dir)
        returned["editor_closed"] = close_res
    return returned