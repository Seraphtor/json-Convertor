from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Sequence, Tuple

try:
    from tkinterdnd2 import COPY, DND_FILES, TkinterDnD
except ImportError:  # Source mode remains usable without the optional package.
    COPY = "copy"
    DND_FILES = None
    TkinterDnD = None

from converter import (
    ConversionError,
    ConversionOptions,
    ConversionResult,
    InvalidProjectError,
    NoSubtitlesError,
    PreparedConversion,
    prepare_conversion,
    result_from_exception,
    validate_output_name,
    write_prepared_conversion,
)


FORMAT_CHOICES: Dict[str, Tuple[str, ...]] = {
    "SRT": ("srt",),
    "TXT": ("txt",),
    "SRT + TXT": ("srt", "txt"),
}


def classify_dropped_input(path: Path) -> str:
    """Return the GUI input mode for one dropped filesystem item."""

    dropped_path = Path(path)
    if dropped_path.is_dir():
        return "folder"
    if dropped_path.is_file() and dropped_path.suffix.casefold() == ".json":
        return "file"
    raise ValueError("只可以拖入一個 JSON 檔案或者資料夾。")


class SubtitleConverterApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("JSON 字幕轉換工具")
        self.root.geometry("760x720")
        self.root.minsize(680, 680)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.input_mode = tk.StringVar(value="file")
        self.input_path = tk.StringVar()
        self.recursive = tk.BooleanVar(value=True)
        self.output_format = tk.StringVar(value="SRT")
        self.custom_name = tk.StringVar()
        self.destination_mode = tk.StringVar(value="source")
        self.output_directory = tk.StringVar()
        self.status_text = tk.StringVar(value="請選擇 JSON 檔案或資料夾。")

        self._events: "queue.Queue[tuple]" = queue.Queue()
        self._cancel_event = threading.Event()
        self._running = False
        self._processed = 0
        self._total = 0

        self._build_interface()
        self._update_mode_controls()
        self._update_destination_controls()
        self._enable_drag_and_drop()
        self.root.after(100, self._poll_events)

    def _build_interface(self) -> None:
        outer = ttk.Frame(self.root, padding=18)
        outer.grid(row=0, column=0, sticky="nsew")
        self.root.rowconfigure(0, weight=1)
        self.root.columnconfigure(0, weight=1)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(7, weight=1)

        title = ttk.Label(
            outer, text="JSON 字幕轉換工具", font=("Microsoft JhengHei UI", 17, "bold")
        )
        title.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 16))

        self.mode_frame = ttk.LabelFrame(outer, text="輸入", padding=12)
        self.mode_frame.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        self.mode_frame.columnconfigure(1, weight=1)

        ttk.Label(self.mode_frame, text="輸入模式：").grid(row=0, column=0, sticky="w")
        mode_choices = ttk.Frame(self.mode_frame)
        mode_choices.grid(row=0, column=1, columnspan=2, sticky="w")
        self.file_mode_radio = ttk.Radiobutton(
            mode_choices,
            text="單一檔案",
            variable=self.input_mode,
            value="file",
            command=self._update_mode_controls,
        )
        self.file_mode_radio.grid(row=0, column=0, padx=(0, 14))
        self.folder_mode_radio = ttk.Radiobutton(
            mode_choices,
            text="資料夾批量",
            variable=self.input_mode,
            value="folder",
            command=self._update_mode_controls,
        )
        self.folder_mode_radio.grid(row=0, column=1)

        ttk.Label(self.mode_frame, text="輸入位置：").grid(
            row=1, column=0, sticky="w", pady=(10, 0)
        )
        self.input_entry = ttk.Entry(self.mode_frame, textvariable=self.input_path)
        self.input_entry.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=(10, 0))
        self.browse_input_button = ttk.Button(
            self.mode_frame, text="瀏覽…", command=self._browse_input
        )
        self.browse_input_button.grid(row=1, column=2, pady=(10, 0))

        self.recursive_check = ttk.Checkbutton(
            self.mode_frame, text="包含子資料夾", variable=self.recursive
        )
        self.recursive_check.grid(row=2, column=1, sticky="w", pady=(8, 0))
        self.drop_hint = ttk.Label(
            self.mode_frame,
            text="亦可以將一個 JSON 檔案或資料夾直接拖放到呢個視窗。",
            foreground="#555555",
        )
        self.drop_hint.grid(row=3, column=1, columnspan=2, sticky="w", pady=(7, 0))

        settings_frame = ttk.LabelFrame(outer, text="輸出設定", padding=12)
        settings_frame.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        settings_frame.columnconfigure(1, weight=1)

        ttk.Label(settings_frame, text="輸出格式：").grid(row=0, column=0, sticky="w")
        self.format_combo = ttk.Combobox(
            settings_frame,
            textvariable=self.output_format,
            values=tuple(FORMAT_CHOICES),
            state="readonly",
            width=16,
        )
        self.format_combo.grid(row=0, column=1, sticky="w")

        self.name_label = ttk.Label(settings_frame, text="輸出檔名：")
        self.name_label.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.name_entry = ttk.Entry(settings_frame, textvariable=self.custom_name)
        self.name_entry.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        self.name_help = ttk.Label(
            settings_frame,
            text="留空會使用原影片名稱；毋須輸入 .srt 或 .txt。",
            foreground="#555555",
        )
        self.name_help.grid(row=2, column=1, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(settings_frame, text="輸出位置：").grid(
            row=3, column=0, sticky="nw", pady=(12, 0)
        )
        destination_choices = ttk.Frame(settings_frame)
        destination_choices.grid(row=3, column=1, columnspan=2, sticky="ew", pady=(8, 0))
        destination_choices.columnconfigure(1, weight=1)
        self.source_destination_radio = ttk.Radiobutton(
            destination_choices,
            text="來源旁邊",
            variable=self.destination_mode,
            value="source",
            command=self._update_destination_controls,
        )
        self.source_destination_radio.grid(
            row=0, column=0, columnspan=3, sticky="w"
        )
        self.custom_destination_radio = ttk.Radiobutton(
            destination_choices,
            text="指定資料夾",
            variable=self.destination_mode,
            value="custom",
            command=self._update_destination_controls,
        )
        self.custom_destination_radio.grid(
            row=1, column=0, sticky="w", pady=(7, 0)
        )
        self.output_entry = ttk.Entry(
            destination_choices, textvariable=self.output_directory
        )
        self.output_entry.grid(row=1, column=1, sticky="ew", padx=8, pady=(7, 0))
        self.browse_output_button = ttk.Button(
            destination_choices, text="瀏覽…", command=self._browse_output
        )
        self.browse_output_button.grid(row=1, column=2, pady=(7, 0))

        progress_frame = ttk.Frame(outer)
        progress_frame.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(2, 8))
        progress_frame.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(progress_frame, mode="determinate", maximum=1)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.progress_label = ttk.Label(progress_frame, text="0 / 0", width=10, anchor="e")
        self.progress_label.grid(row=0, column=1, padx=(10, 0))

        ttk.Label(outer, textvariable=self.status_text).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(0, 8)
        )

        log_frame = ttk.LabelFrame(outer, text="處理結果", padding=8)
        log_frame.grid(row=7, column=0, columnspan=3, sticky="nsew", pady=(0, 12))
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log = tk.Text(
            log_frame,
            height=10,
            wrap="word",
            state="disabled",
            font=("Microsoft JhengHei UI", 9),
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

        button_frame = ttk.Frame(outer)
        button_frame.grid(row=8, column=0, columnspan=3, sticky="e")
        self.start_button = ttk.Button(
            button_frame, text="開始轉換", command=self._start_conversion
        )
        self.start_button.grid(row=0, column=0, padx=(0, 8))
        self.cancel_button = ttk.Button(
            button_frame, text="取消", command=self._cancel, state="disabled"
        )
        self.cancel_button.grid(row=0, column=1)

    def _update_mode_controls(self) -> None:
        is_batch = self.input_mode.get() == "folder"
        self.recursive_check.configure(state="normal" if is_batch else "disabled")
        if is_batch:
            self.name_label.configure(text="輸出檔名前綴：")
            self.name_help.configure(
                text="留空會使用每個原影片名稱；填寫後格式為「前綴_原名稱」。"
            )
        else:
            self.name_label.configure(text="輸出檔名：")
            self.name_help.configure(
                text="留空會使用原影片名稱；毋須輸入 .srt 或 .txt。"
            )

    def _update_destination_controls(self) -> None:
        custom = self.destination_mode.get() == "custom"
        state = "normal" if custom else "disabled"
        self.output_entry.configure(state=state)
        self.browse_output_button.configure(state=state)

    def _browse_input(self) -> None:
        if self.input_mode.get() == "file":
            selected = filedialog.askopenfilename(
                title="選擇 JSON 檔案",
                filetypes=(("JSON 檔案", "*.json"), ("所有檔案", "*.*")),
            )
        else:
            selected = filedialog.askdirectory(title="選擇包含 JSON 嘅資料夾")
        if selected:
            self.input_path.set(selected)

    def _browse_output(self) -> None:
        selected = filedialog.askdirectory(title="選擇輸出資料夾")
        if selected:
            self.output_directory.set(selected)

    def _enable_drag_and_drop(self) -> None:
        if DND_FILES is None or not hasattr(self.root, "drop_target_register"):
            self.drop_hint.configure(text="可使用「瀏覽」選擇 JSON 檔案或資料夾。")
            return
        self.root.drop_target_register(DND_FILES)
        self.root.dnd_bind("<<DropEnter>>", self._on_drop_enter)
        self.root.dnd_bind("<<DropLeave>>", self._on_drop_leave)
        self.root.dnd_bind("<<Drop>>", self._on_drop)

    def _on_drop_enter(self, _event) -> str:
        if not self._running:
            self.status_text.set("放開滑鼠即可載入 JSON 檔案或資料夾。")
        return COPY

    def _on_drop_leave(self, _event) -> str:
        if not self._running:
            self.status_text.set("請選擇或拖入 JSON 檔案或資料夾。")
        return COPY

    def _on_drop(self, event) -> str:
        if self._running:
            self.status_text.set("轉換進行期間唔可以更改輸入位置。")
            return COPY

        try:
            dropped_items = tuple(self.root.tk.splitlist(event.data))
        except (tk.TclError, TypeError):
            dropped_items = ()
        if len(dropped_items) != 1:
            messagebox.showerror(
                "拖放錯誤", "每次只可以拖入一個 JSON 檔案或者一個資料夾。"
            )
            return COPY

        dropped_path = Path(dropped_items[0])
        try:
            mode = classify_dropped_input(dropped_path)
        except ValueError as error:
            messagebox.showerror("拖放錯誤", str(error))
            return COPY

        self.input_mode.set(mode)
        self.input_path.set(str(dropped_path))
        self._update_mode_controls()
        item_type = "資料夾" if mode == "folder" else "JSON 檔案"
        self.status_text.set(f"已載入{item_type}：{dropped_path.name}")
        return COPY

    def _start_conversion(self) -> None:
        if self._running:
            return

        mode = self.input_mode.get()
        source = Path(self.input_path.get().strip())
        if mode == "file":
            if not source.is_file() or source.suffix.casefold() != ".json":
                messagebox.showerror("輸入錯誤", "請選擇一個有效 JSON 檔案。")
                return
        elif not source.is_dir():
            messagebox.showerror("輸入錯誤", "請選擇一個有效資料夾。")
            return

        entered_name = self.custom_name.get().strip()
        if entered_name:
            try:
                validate_output_name(entered_name)
            except ConversionError as error:
                messagebox.showerror("輸出名稱錯誤", str(error))
                self.name_entry.focus_set()
                return

        custom_destination: Optional[Path] = None
        if self.destination_mode.get() == "custom":
            raw_destination = self.output_directory.get().strip()
            if not raw_destination:
                messagebox.showerror("輸出錯誤", "請選擇輸出資料夾。")
                return
            custom_destination = Path(raw_destination)
            if custom_destination.exists() and not custom_destination.is_dir():
                messagebox.showerror("輸出錯誤", "指定輸出位置唔係資料夾。")
                return

        formats = FORMAT_CHOICES[self.output_format.get()]
        config = {
            "batch": mode == "folder",
            "source": source,
            "recursive": bool(self.recursive.get()),
            "formats": formats,
            "entered_name": entered_name or None,
            "destination": custom_destination,
        }

        self._running = True
        self._processed = 0
        self._total = 0
        self._cancel_event.clear()
        self.progress.configure(maximum=1, value=0)
        self.progress_label.configure(text="0 / 0")
        self._clear_log()
        self._set_form_state(False)
        self.cancel_button.configure(state="normal")
        self.status_text.set("正在尋找同檢查 JSON…")
        threading.Thread(
            target=self._preflight_worker, args=(config,), daemon=True
        ).start()

    def _discover_files(self, config: dict) -> List[Path]:
        source: Path = config["source"]
        if not config["batch"]:
            return [source]
        iterator = source.rglob("*.json") if config["recursive"] else source.glob("*.json")
        return sorted(
            (path for path in iterator if path.is_file()),
            key=lambda path: str(path).casefold(),
        )

    def _destination_for(self, input_path: Path, config: dict) -> Optional[Path]:
        selected: Optional[Path] = config["destination"]
        if selected is None:
            return None
        if not config["batch"]:
            return selected
        relative_parent = input_path.parent.relative_to(config["source"])
        return selected / relative_parent

    def _preflight_worker(self, config: dict) -> None:
        try:
            files = self._discover_files(config)
        except OSError as error:
            self._events.put(("fatal", f"未能讀取輸入資料夾：{error}"))
            return

        if not files:
            self._events.put(("fatal", "所選位置搵唔到 JSON 檔案。"))
            return

        self._events.put(("total", len(files)))
        prepared_items: List[PreparedConversion] = []
        initial_results: List[ConversionResult] = []
        conflicts: List[Path] = []
        claimed_outputs: Dict[str, Path] = {}

        for number, input_path in enumerate(files, 1):
            if self._cancel_event.is_set():
                break
            self._events.put(
                ("status", f"正在檢查 {number} / {len(files)}：{input_path.name}")
            )
            options = ConversionOptions(
                formats=tuple(config["formats"]),
                output_directory=self._destination_for(input_path, config),
                custom_name=config["entered_name"] if not config["batch"] else None,
                batch_prefix=config["entered_name"] if config["batch"] else None,
                batch_mode=config["batch"],
            )
            try:
                prepared = prepare_conversion(input_path, options)
            except (ConversionError, json.JSONDecodeError, OSError) as error:
                initial_results.append(result_from_exception(input_path, error))
                continue

            duplicate_of: Optional[Path] = None
            for output_path in prepared.output_paths:
                key = str(output_path.resolve()).casefold()
                if key in claimed_outputs:
                    duplicate_of = claimed_outputs[key]
                    break
            if duplicate_of is not None:
                initial_results.append(
                    ConversionResult(
                        input_path,
                        (),
                        "failed",
                        f"同另一個 JSON 使用相同輸出檔：{duplicate_of.name}",
                    )
                )
                continue

            for output_path in prepared.output_paths:
                claimed_outputs[str(output_path.resolve()).casefold()] = output_path
                if output_path.exists():
                    conflicts.append(output_path)
            prepared_items.append(prepared)

        self._events.put(
            (
                "preflight_ready",
                prepared_items,
                initial_results,
                conflicts,
                len(files),
                self._cancel_event.is_set(),
            )
        )

    def _on_preflight_ready(
        self,
        prepared_items: Sequence[PreparedConversion],
        initial_results: Sequence[ConversionResult],
        conflicts: Sequence[Path],
        total: int,
        was_cancelled: bool,
    ) -> None:
        if was_cancelled or self._cancel_event.is_set():
            self._finish(list(initial_results), True)
            return

        overwrite = False
        if conflicts:
            visible = "\n".join(f"• {path}" for path in conflicts[:12])
            remaining = len(conflicts) - min(len(conflicts), 12)
            if remaining:
                visible += f"\n…另外 {remaining} 個"
            overwrite = messagebox.askyesno(
                "輸出檔已存在",
                f"以下 {len(conflicts)} 個輸出檔已存在：\n\n{visible}\n\n係咪覆蓋？",
            )

        self.status_text.set("正在轉換字幕…")
        threading.Thread(
            target=self._conversion_worker,
            args=(list(prepared_items), list(initial_results), overwrite, total),
            daemon=True,
        ).start()

    def _conversion_worker(
        self,
        prepared_items: List[PreparedConversion],
        initial_results: List[ConversionResult],
        overwrite: bool,
        total: int,
    ) -> None:
        all_results: List[ConversionResult] = []
        for result in initial_results:
            all_results.append(result)
            self._events.put(("result", result))

        for prepared in prepared_items:
            if self._cancel_event.is_set():
                break
            result = write_prepared_conversion(prepared, overwrite=overwrite)
            all_results.append(result)
            self._events.put(("result", result))

        self._events.put(
            ("done", all_results, self._cancel_event.is_set(), total)
        )

    def _poll_events(self) -> None:
        try:
            while True:
                event = self._events.get_nowait()
                kind = event[0]
                if kind == "status":
                    self.status_text.set(event[1])
                elif kind == "total":
                    self._total = event[1]
                    self.progress.configure(maximum=max(1, self._total))
                    self.progress_label.configure(text=f"0 / {self._total}")
                elif kind == "preflight_ready":
                    self._on_preflight_ready(*event[1:])
                elif kind == "result":
                    self._record_result(event[1])
                elif kind == "done":
                    self._finish(event[1], event[2])
                elif kind == "fatal":
                    self._fatal(event[1])
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(100, self._poll_events)

    def _record_result(self, result: ConversionResult) -> None:
        self._processed += 1
        self.progress.configure(value=self._processed)
        self.progress_label.configure(text=f"{self._processed} / {self._total}")
        markers = {"success": "成功", "skipped": "跳過", "failed": "失敗"}
        outputs = ""
        if result.outputs:
            outputs = " → " + ", ".join(path.name for path in result.outputs)
        self._append_log(
            f"[{markers[result.status]}] {result.input_path}{outputs}\n    {result.message}\n"
        )

    def _finish(self, results: List[ConversionResult], cancelled: bool) -> None:
        if not self._running:
            return
        self._running = False
        self._set_form_state(True)
        self.cancel_button.configure(state="disabled")
        success = sum(result.status == "success" for result in results)
        skipped = sum(result.status == "skipped" for result in results)
        failed = sum(result.status == "failed" for result in results)
        summary = f"成功 {success} 個，跳過 {skipped} 個，失敗 {failed} 個。"
        if cancelled:
            self.status_text.set(f"已取消；{summary}")
            messagebox.showinfo("已取消", summary)
        else:
            self.status_text.set(f"處理完成；{summary}")
            if failed:
                messagebox.showwarning("處理完成", summary + "\n詳情請睇處理結果。")
            else:
                messagebox.showinfo("處理完成", summary)

    def _fatal(self, message: str) -> None:
        self._running = False
        self._set_form_state(True)
        self.cancel_button.configure(state="disabled")
        self.status_text.set(message)
        messagebox.showerror("未能開始轉換", message)

    def _cancel(self) -> None:
        if self._running:
            self._cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self.status_text.set("正在取消；目前檔案完成後會停止…")

    def _set_form_state(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for widget in (
            self.input_entry,
            self.browse_input_button,
            self.name_entry,
            self.start_button,
            self.file_mode_radio,
            self.folder_mode_radio,
            self.source_destination_radio,
            self.custom_destination_radio,
        ):
            widget.configure(state=state)
        self.format_combo.configure(state="readonly" if enabled else "disabled")
        if enabled:
            self._update_mode_controls()
            self._update_destination_controls()
        else:
            self.recursive_check.configure(state="disabled")
            self.output_entry.configure(state="disabled")
            self.browse_output_button.configure(state="disabled")

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _on_close(self) -> None:
        if self._running and not messagebox.askyesno(
            "結束程式", "轉換仍然進行中。係咪取消並結束？"
        ):
            return
        self._cancel_event.set()
        self.root.destroy()


def main() -> None:
    root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    try:
        ttk.Style(root).theme_use("vista")
    except tk.TclError:
        pass
    SubtitleConverterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
