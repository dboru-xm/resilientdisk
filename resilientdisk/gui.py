"""V1.3.0 Tkinter 默认 GUI 向导与可单测的纯逻辑层。

本模块顶层**不导入 tkinter**：``job_argv_for`` / ``effective_create_image`` 等
纯逻辑可在无显示环境、无 tkinter 的解释器中单元测试；只有 ``run_gui()``
才惰性加载 tkinter 并创建窗口。
"""

from __future__ import annotations

import datetime
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from . import winio
from .presets import (
    MODE_PRESETS,
    STANDARD_CHECK,
    ModePreset,
)
from .util import human_size
from .paths import DataRootError, PathResolver

# 仅 run_gui() 填充；给类型检查与阅读用（运行时可为 None）。
tk = None
ttk = None
messagebox = None


class TkUnavailableError(RuntimeError):
    """tkinter 缺失或 Tk 初始化失败，CLI 应回退到文本向导。"""


def default_image_path(
    timestamp: str | None = None,
    data_root: str | Path | None = None,
) -> str:
    """GUI 镜像路径默认值：``<data_root>/ResilientDisk_Images/rescue_<时间戳>.img``。

    V1.4.0 起与 CLI 共用 ``PathResolver``（冻结版根目录 = exe 同目录；
    源码运行 = CWD；``RESILIENTDISK_DATA`` 可覆盖），不再固定相对 CWD。
    """
    stamp = timestamp or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if data_root is None:
        resolver = PathResolver.from_environment()
    else:
        resolver = PathResolver.resolve(data_dir=str(data_root))
    return str(resolver.default_image_path(stamp))


def default_report_dir(
    scan_id: int | None = None,
    prefix: str = "scan",
    timestamp: str | None = None,
    data_root: str | Path | None = None,
) -> str:
    """GUI 任务完成后的默认报告目录（由 CLI 的同一 ``PathResolver`` 生成）。"""
    stamp = timestamp or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if data_root is None:
        resolver = PathResolver.from_environment()
    else:
        resolver = PathResolver.resolve(data_dir=str(data_root))
    return str(resolver.new_report_dir(scan_id, prefix, stamp))


def effective_create_image(preset: ModePreset, requested: bool) -> bool:
    """抢救模式强制勾选（不可取消）；体检/保守扫描按用户复选框。"""
    if preset.image_locked:
        return True
    return bool(requested)


def validate_image_path(image_path: str, source_letter: str | None = None) -> str:
    """校验镜像路径非空且不位于待检查/抢救的源盘上。"""
    text = str(image_path or "").strip()
    if not text:
        raise ValueError("已勾选“同时创建磁盘镜像”，请填写镜像保存路径。")
    path = Path(text).expanduser()
    source = str(source_letter or "").strip().rstrip("\\/:")
    if source and len(source) == 1 and source.isalpha():
        source_drive = f"{source.upper()}:"
        if path.resolve().drive.upper() == source_drive:
            raise ValueError(f"镜像不能保存在正在检查/抢救的源盘 {source_drive} 上，请换到另一块磁盘。")
    return text


def validate_data_dir(data_dir: str | Path | None, source_letter: str | None = None) -> str:
    """校验 GUI 选择的数据根目录（纯校验，不创建/不写任何目录）。

    数据目录不能位于待检查/抢救的源盘上；否则后续 DB/报告/日志/镜像都可能写回源盘。
    """
    text = str(data_dir or "").strip()
    if not text:
        raise ValueError("请填写数据目录（DB/计划/报告/镜像/日志将统一保存到该目录）。")
    path = Path(text).expanduser()
    try:
        if path.exists() and not path.is_dir():
            raise ValueError(f"数据目录路径已存在但不是文件夹：{path}")
    except OSError:
        pass
    source = str(source_letter or "").strip().rstrip("\\/:")
    if source and len(source) == 1 and source.isalpha():
        source_drive = f"{source.upper()}:"
        if path.resolve().drive.upper() == source_drive:
            raise ValueError(
                f"数据目录不能位于正在检查/抢救的源盘 {source_drive} 上，请选择其他磁盘上的文件夹。"
            )
    return text


def job_argv_for(
    preset: ModePreset,
    volume: str,
    create_image: bool,
    image_path: str | None = None,
    *,
    yes: bool = True,
    no_open: bool = True,
    data_dir: str | Path | None = None,
) -> list[str]:
    """把“模式 + 是否镜像 + 路径”映射为真正执行的 CLI 参数（逻辑层）。"""
    target = str(volume or "").strip()
    if not target:
        raise ValueError("请选择一个卷。")
    letter = target.rstrip("\\").rstrip(":")
    if len(letter) != 1 or not letter.isalpha():
        raise ValueError(f"无效盘符: {target}")
    letter = letter.upper()

    wants_image = effective_create_image(preset, create_image)
    if preset.image_locked and not wants_image:  # pragma: no cover - 防御性
        raise ValueError("抢救模式必须创建镜像，不能取消。")
    if wants_image:
        path_text = validate_image_path(str(image_path or ""), letter)
    else:
        path_text = None
    data_text = validate_data_dir(data_dir, letter) if data_dir not in (None, "") else None

    if preset.is_check:
        args = ["check", f"{letter}:"]
        if preset.quick:
            args.append("--quick")
        if wants_image:
            args.extend(["--create-image", path_text])
    else:
        args = ["scan", "--volume", f"{letter}:"]
        if preset.conservative:
            args.append("--conservative")
        if preset.gentle:
            args.append("--gentle")
        args.extend(preset.extra_scan_args)
        if wants_image:
            args.extend(["--make-image", path_text])
    if data_text is not None:
        args.extend(["--data-dir", data_text])
    if yes:
        args.append("--yes")
    if no_open:
        args.append("--no-open")
    return args


def _open_directory(path: str) -> bool:
    """自动打开报告目录；失败不弹异常（进度窗口会显示路径）。"""
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
            return True
        subprocess.Popen(["xdg-open", path])
        return True
    except (OSError, ValueError):
        return False


def _volume_display(volume: dict) -> str:
    root = str(volume.get("root") or (str(volume.get("letter") or "") + ":\\"))
    fs = volume.get("filesystem") or "未知"
    size = human_size(volume.get("total_bytes") or 0)
    label = (volume.get("label") or "").strip() or "无标签"
    return f"{root}  {fs}  {size}  {label}"


def run_gui() -> int:
    """创建并运行 Tkinter 向导；Tk 不可用时抛 TkUnavailableError 交给 CLI 回退。"""
    global tk, ttk, messagebox
    try:
        import tkinter as tk_module
        from tkinter import messagebox as messagebox_module
        from tkinter import ttk as ttk_module
    except Exception as exc:  # ImportError / 缺少 Tcl/Tk DLL
        raise TkUnavailableError(str(exc)) from exc
    tk = tk_module
    ttk = ttk_module
    messagebox = messagebox_module
    try:
        root = tk.Tk()
    except Exception as exc:
        raise TkUnavailableError(str(exc)) from exc
    try:
        app = _WizardApp(root)
        root.mainloop()
        return int(app.exit_code)
    finally:
        try:
            root.destroy()
        except Exception:
            pass


class _WizardApp:
    """朴素 Tkinter 向导；不联网、不常驻，所有子命令仍在独立工作线程里调用 CLI。"""

    def __init__(self, root):
        self.root = root
        self.exit_code = 0
        self._busy = False
        self._progress_window = None
        self._progress_bar = None
        self._progress_label = None
        self._queue: queue.Queue = queue.Queue()
        self._advanced_visible = False

        root.title("ResilientDisk 向导")
        root.geometry("780x560")
        root.minsize(700, 520)
        root.protocol("WM_DELETE_WINDOW", self._exit)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        try:
            volumes = [
                item for item in winio.list_volumes()
                if int(item.get("total_bytes") or 0) > 0
            ]
        except OSError as exc:
            volumes = []
            self._load_error = str(exc)
        else:
            self._load_error = ""
        self.volumes = volumes
        self.preset_by_label = {preset.label: preset for preset in MODE_PRESETS}
        self.preset = STANDARD_CHECK

        title = ttk.Label(
            root,
            text="ResilientDisk：先选盘，再选体检或抢救模式",
            font=("TkDefaultFont", 13, "bold"),
        )
        title.grid(row=0, column=0, sticky="w", padx=16, pady=(14, 6))

        form = ttk.Frame(root)
        form.grid(row=1, column=0, sticky="nsew", padx=16, pady=6)
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="数据目录：").grid(row=0, column=0, sticky="w", pady=7)
        self.data_root_var = tk.StringVar(value=str(PathResolver.from_environment().root))
        data_row = ttk.Frame(form)
        data_row.grid(row=0, column=1, sticky="ew", pady=7)
        data_row.columnconfigure(0, weight=1)
        self.data_entry = ttk.Entry(data_row, textvariable=self.data_root_var)
        self.data_entry.grid(row=0, column=0, sticky="ew")
        self.choose_data_button = ttk.Button(
            data_row, text="选择…", width=8, command=self._choose_data_dir
        )
        self.choose_data_button.grid(row=0, column=1, padx=(6, 0))
        self.new_data_button = ttk.Button(
            data_row, text="新建…", width=8, command=self._new_data_dir
        )
        self.new_data_button.grid(row=0, column=2, padx=(6, 0))

        ttk.Label(form, text="目标卷：").grid(row=1, column=0, sticky="w", pady=7)
        self.volume_combo = ttk.Combobox(
            form, state="readonly", values=[_volume_display(v) for v in volumes]
        )
        self.volume_combo.grid(row=1, column=1, sticky="ew", pady=7)
        if volumes:
            self.volume_combo.current(0)

        ttk.Label(form, text="模式：").grid(row=2, column=0, sticky="nw", pady=7)
        self.mode_var = tk.StringVar(value=self.preset.label)
        mode_frame = ttk.Frame(form)
        mode_frame.grid(row=2, column=1, sticky="w", pady=2)
        for index, preset in enumerate(MODE_PRESETS):
            ttk.Radiobutton(
                mode_frame,
                text=preset.label,
                value=preset.label,
                variable=self.mode_var,
                command=self._on_mode_change,
            ).grid(row=index, column=0, sticky="w", pady=3)

        self.image_var = tk.BooleanVar(value=False)
        self.image_check = ttk.Checkbutton(
            form,
            text="同时创建磁盘镜像",
            variable=self.image_var,
            command=self._on_image_toggle,
        )
        self.image_check.grid(row=3, column=1, sticky="w", pady=(12, 2))

        self._image_stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self._auto_image_path = default_image_path(
            self._image_stamp, data_root=self.data_root_var.get()
        )
        ttk.Label(form, text="镜像路径：").grid(row=4, column=0, sticky="w", pady=7)
        self.image_path_var = tk.StringVar(value=self._auto_image_path)
        self.image_entry = ttk.Entry(form, textvariable=self.image_path_var)
        self.image_entry.grid(row=4, column=1, sticky="ew", pady=7)

        self.hint_var = tk.StringVar(value="")
        hint = ttk.Label(form, textvariable=self.hint_var, foreground="#555555")
        hint.grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 4))

        # 高级参数折叠面板（grid_remove 初始隐藏）。
        self.advanced_frame = ttk.LabelFrame(root, text="高级参数（当前模式预设）")
        self.advanced_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=4)
        self.advanced_frame.columnconfigure(0, weight=1)
        self.advanced_summary_var = tk.StringVar(value="")
        ttk.Label(
            self.advanced_frame, textvariable=self.advanced_summary_var, wraplength=690
        ).grid(row=0, column=0, sticky="w", padx=8, pady=(6, 2))
        self.advanced_cli_var = tk.StringVar(value="")
        ttk.Label(
            self.advanced_frame, textvariable=self.advanced_cli_var, wraplength=690
        ).grid(row=1, column=0, sticky="w", padx=8, pady=2)
        ttk.Label(
            self.advanced_frame,
            text="高级用户仍可用全部 CLI 参数覆盖；本页只提供 5 档模式预设与镜像勾选。",
            wraplength=690,
        ).grid(row=2, column=0, sticky="w", padx=8, pady=(2, 6))
        self.advanced_frame.grid_remove()

        buttons = ttk.Frame(root)
        buttons.grid(row=3, column=0, sticky="ew", padx=16, pady=(10, 14))
        self.start_button = ttk.Button(buttons, text="开始", command=self._start)
        self.start_button.pack(side="left", padx=(0, 8))
        self.resume_button = ttk.Button(buttons, text="恢复上次", command=self._resume_latest)
        self.resume_button.pack(side="left", padx=8)
        self.advanced_button = ttk.Button(
            buttons, text="高级参数 ▸", command=self._toggle_advanced
        )
        self.advanced_button.pack(side="left", padx=8)
        ttk.Button(buttons, text="退出", command=self._exit).pack(side="right")

        self.data_root_var.trace_add("write", self._on_data_dir_changed)
        self._update_advanced_summary()
        self._on_mode_change()
        if self._load_error or not volumes:
            root.after(100, self._show_no_volumes)

    def _show_no_volumes(self):
        if self._load_error:
            messagebox.showerror("无法枚举卷", self._load_error, parent=self.root)
        else:
            messagebox.showwarning(
                "未发现可用卷", "请确认设备已插好，并以管理员身份运行本程序。", parent=self.root
            )

    def _on_mode_change(self, *_args):
        self.preset = self.preset_by_label.get(self.mode_var.get(), STANDARD_CHECK)
        if self.preset.image_locked:
            self.image_var.set(True)
            self.image_check.configure(state="disabled")
            self.hint_var.set("抢救模式默认并强制创建镜像（保证能把读出的数据保留为 .img）。")
        else:
            self.image_var.set(bool(self.preset.image_default))
            self.image_check.configure(state="normal")
            if self.preset.is_check:
                self.hint_var.set("体检默认不建镜像，可勾选“同时创建磁盘镜像”；体检只读扫一遍，不做 Pass 2/surgical。")
            else:
                self.hint_var.set("保守扫描默认不建镜像，可按需勾选；只读访问源设备。")
        self._on_image_toggle()
        self._update_advanced_summary()

    def _on_image_toggle(self, *_args):
        if self.image_var.get():
            self.image_entry.configure(state="normal")
        else:
            self.image_entry.configure(state="disabled")

    def _source_letter(self) -> str:
        volume = self._selected_volume()
        if not volume:
            return ""
        return str(volume.get("letter") or "")

    def _on_data_dir_changed(self, *_args):
        """目录输入变化时同步默认镜像路径（仅当镜像路径仍是自动默认值时）。"""
        if not hasattr(self, "image_path_var"):
            return
        root_text = self.data_root_var.get().strip()
        try:
            new_default = default_image_path(
                self._image_stamp, data_root=root_text or None
            )
        except Exception:
            return
        if self.image_path_var.get() == self._auto_image_path:
            self.image_path_var.set(new_default)
        self._auto_image_path = new_default
        self._update_advanced_summary()

    def _choose_data_dir(self):
        """选择已有数据根目录（系统目录对话框自带“新建文件夹”）。"""
        from tkinter import filedialog

        current_text = self.data_root_var.get().strip()
        current = Path(current_text).expanduser() if current_text else None
        if current is not None and current.is_dir():
            initial = current
        elif current is not None and str(current.parent) not in ("", "."):
            initial = current.parent
        else:
            initial = PathResolver.from_environment().root
        try:
            chosen = filedialog.askdirectory(
                parent=self.root,
                initialdir=str(initial),
                mustexist=True,
                title="选择数据根目录（可在对话框中新建文件夹）",
            )
        except Exception as exc:
            messagebox.showerror("无法选择数据目录", str(exc), parent=self.root)
            return
        if not chosen:
            return
        try:
            chosen = validate_data_dir(chosen, self._source_letter())
        except ValueError as exc:
            messagebox.showwarning("数据目录不可用", str(exc), parent=self.root)
            return
        self.data_root_var.set(str(Path(chosen).expanduser()))

    def _new_data_dir(self):
        """弹出输入框新建数据根目录（目录不存在时自动创建并做可写检查）。"""
        from tkinter import simpledialog

        current_text = self.data_root_var.get().strip()
        current = (
            Path(current_text).expanduser()
            if current_text
            else PathResolver.from_environment().root
        )
        if current.exists() and not current.is_dir():
            current = current.parent
        if current.is_dir():
            initial = current / "ResilientDisk_Data"
        elif str(current.parent) not in ("", "."):
            initial = current.parent / "ResilientDisk_Data"
        else:
            initial = PathResolver.from_environment().root / "ResilientDisk_Data"
        chosen = simpledialog.askstring(
            "新建数据目录",
            "输入要新建的数据目录完整路径\n（不存在会自动创建，父目录必须可写）：",
            initialvalue=str(initial),
            parent=self.root,
        )
        if not chosen:
            return
        try:
            text = validate_data_dir(chosen, self._source_letter())
            resolver = PathResolver.resolve(data_dir=text)
            resolver.ensure_writable()
        except (ValueError, DataRootError, OSError) as exc:
            messagebox.showerror("无法新建数据目录", str(exc), parent=self.root)
            return
        self.data_root_var.set(str(resolver.root))

    def _update_advanced_summary(self):
        preset = self.preset
        target = self._selected_volume()
        letter = (target.get("letter") or "G") if target else "G"
        image = self.image_path_var.get() if effective_create_image(preset, self.image_var.get()) else None
        self.advanced_summary_var.set(preset.parameter_summary())
        try:
            argv = job_argv_for(
                preset,
                letter,
                self.image_var.get(),
                image,
                yes=False,
                no_open=True,
                data_dir=self.data_root_var.get(),
            )
            self.advanced_cli_var.set("等价 CLI：" + " ".join(argv))
        except ValueError:
            self.advanced_cli_var.set("等价 CLI：请先填写安全的数据目录 / 镜像路径。")

    def _toggle_advanced(self):
        self._advanced_visible = not self._advanced_visible
        if self._advanced_visible:
            self.advanced_frame.grid()
            self.advanced_button.configure(text="高级参数 ▾")
            self._update_advanced_summary()
        else:
            self.advanced_frame.grid_remove()
            self.advanced_button.configure(text="高级参数 ▸")

    def _selected_volume(self) -> dict | None:
        index = self.volume_combo.current()
        if 0 <= index < len(self.volumes):
            return self.volumes[index]
        return None

    def _start(self):
        if self._busy:
            return
        volume = self._selected_volume()
        if volume is None:
            messagebox.showwarning("请选择卷", "请先在下拉框中选择目标卷。", parent=self.root)
            return
        volume_letter = str(volume.get("letter") or "")
        if not winio.is_admin():
            messagebox.showerror(
                "需要管理员权限",
                "读取卷需要管理员权限。请关闭本窗口，右键 resilientdisk.exe → “以管理员身份运行”后重试。",
                parent=self.root,
            )
            return
        try:
            data_text = validate_data_dir(self.data_root_var.get(), volume_letter)
            paths = PathResolver.resolve(data_dir=data_text).ensure_writable()
        except ValueError as exc:
            messagebox.showwarning("数据目录无效", str(exc), parent=self.root)
            return
        except (DataRootError, OSError) as exc:
            messagebox.showerror("数据目录不可写", str(exc), parent=self.root)
            return
        self.data_root_var.set(str(paths.root))
        preset = self.preset
        checked = effective_create_image(preset, self.image_var.get())
        try:
            argv = job_argv_for(
                preset,
                volume_letter,
                checked,
                self.image_path_var.get(),
                data_dir=str(paths.root),
            )
        except ValueError as exc:
            messagebox.showwarning("参数不完整", str(exc), parent=self.root)
            return
        self._start_job(argv, f"{preset.label} - {volume.get('root') or volume.get('letter')}")

    def _resume_latest(self):
        if self._busy:
            return
        try:
            data_text = validate_data_dir(self.data_root_var.get(), self._source_letter())
            paths = PathResolver.resolve(data_dir=data_text).ensure_writable()
        except ValueError as exc:
            messagebox.showwarning("数据目录无效", str(exc), parent=self.root)
            return
        except (DataRootError, OSError) as exc:
            messagebox.showerror("数据目录不可写", str(exc), parent=self.root)
            return
        self.data_root_var.set(str(paths.root))
        try:
            from .store import Store
        except Exception as exc:  # pragma: no cover
            messagebox.showerror("无法恢复", str(exc), parent=self.root)
            return
        store = None
        try:
            store = Store(paths.db_path)
            row = store.latest_unfinished_scan()
            if row is None:
                messagebox.showinfo("恢复上次", "没有未完成的扫描，无需续传。", parent=self.root)
                return
            if row["target_kind"] == "volume":
                from .reset import volume_letter

                target_letter = volume_letter(str(row["target"] or ""))
                if target_letter and (
                    paths.root.drive.rstrip("\\/:").upper()
                    == target_letter.rstrip("\\/:").upper()
                ):
                    messagebox.showerror(
                        "数据目录位于源盘",
                        f"数据目录 {paths.root} 位于待恢复扫描的源盘 {target_letter}: 上；"
                        "请改用其他磁盘上的数据目录。",
                        parent=self.root,
                    )
                    return
            scan_id = int(row["id"])
        except Exception as exc:
            messagebox.showerror("无法恢复", f"读取扫描数据库失败：{exc}", parent=self.root)
            return
        finally:
            if store is not None:
                store.close()
        self._start_job(
            ["resume", "--latest", "--no-open", "--data-dir", str(paths.root)],
            f"恢复上次扫描 #{scan_id}",
        )

    def _start_job(self, argv: list[str], title: str):
        self._busy = True
        self.start_button.configure(state="disabled")
        self.resume_button.configure(state="disabled")
        self._show_progress_window(title)

        def worker():
            result = {
                "code": 1,
                "error": "",
                "report_dir": None,
                "argv": list(argv),
            }
            try:
                from . import cli as cli_module

                result["code"] = int(cli_module.main(list(argv)) or 0)
                report_dir = getattr(cli_module, "_LAST_REPORT_DIR", None)
                result["report_dir"] = str(report_dir) if report_dir else None
            except BaseException as exc:  # 工作线程里所有异常都要回传 GUI
                result["error"] = f"{type(exc).__name__}: {exc}"
            self._queue.put(result)

        threading.Thread(target=worker, name="resilientdisk-gui-worker", daemon=True).start()
        self.root.after(120, self._poll_job)

    def _show_progress_window(self, title: str):
        window = tk.Toplevel(self.root)
        window.title("ResilientDisk - 正在运行")
        window.transient(self.root)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", lambda: None)
        ttk.Label(window, text=title, font=("TkDefaultFont", 11, "bold")).pack(
            padx=18, pady=(16, 6)
        )
        self._progress_label = ttk.Label(
            window,
            text="正在只读访问设备并检查数据；请勿拔出设备。\n下方为运行指示，详细日志见控制台或 logs 目录。",
            justify="left",
        )
        self._progress_label.pack(padx=18, pady=6, anchor="w")
        self._progress_bar = ttk.Progressbar(window, mode="indeterminate", length=430)
        self._progress_bar.pack(padx=18, pady=12)
        self._progress_bar.start(12)
        self._progress_window = window
        window.update_idletasks()
        try:
            x = self.root.winfo_rootx() + 100
            y = self.root.winfo_rooty() + 120
            window.geometry(f"+{x}+{y}")
        except Exception:
            pass

    def _poll_job(self):
        try:
            result = self._queue.get_nowait()
        except queue.Empty:
            self.root.after(120, self._poll_job)
            return
        self._finish_job(result)

    def _finish_job(self, result: dict):
        if self._progress_bar is not None:
            try:
                self._progress_bar.stop()
            except Exception:
                pass
        if self._progress_window is not None:
            try:
                self._progress_window.destroy()
            except Exception:
                pass
        self._progress_window = None
        self._progress_bar = None
        self._busy = False
        self.start_button.configure(state="normal")
        self.resume_button.configure(state="normal")

        code = int(result.get("code") or 0)
        error = str(result.get("error") or "")
        report_dir = result.get("report_dir")
        if error:
            messagebox.showerror("运行失败", error, parent=self.root)
            self._update_advanced_summary()
            return
        if code == 0:
            if report_dir:
                opened = _open_directory(str(report_dir)) if Path(str(report_dir)).exists() else False
                note = "已自动打开报告目录。" if opened else f"报告目录：{report_dir}"
            else:
                note = "任务已完成。"
            messagebox.showinfo("完成", note, parent=self.root)
        else:
            detail = f"任务未正常完成（退出码 {code}）。"
            if code == 130:
                detail += "\n扫描已中断，断点已保存，可在主界面点击“恢复上次”。"
            elif code == 3:
                detail += "\n设备掉线，断点已保存；重新插好设备后可点击“恢复上次”。"
            elif code == 2:
                detail += "\n参数、权限或设备打开失败，请查看控制台/日志。"
            if report_dir:
                detail += f"\n已保存的报告目录：{report_dir}"
            messagebox.showwarning("未完成", detail, parent=self.root)
        self._update_advanced_summary()

    def _exit(self):
        if self._busy:
            messagebox.showwarning(
                "任务正在运行",
                "只读体检/抢救正在运行；请等待完成或在控制台按 Ctrl+C 中断后再退出。",
                parent=self.root,
            )
            return
        try:
            self.root.destroy()
        except Exception:
            pass


__all__ = [
    "TkUnavailableError",
    "default_image_path",
    "default_report_dir",
    "effective_create_image",
    "validate_image_path",
    "validate_data_dir",
    "job_argv_for",
    "run_gui",
]
