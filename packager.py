import os
import sys
import subprocess
import threading
import queue
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter import ttk

# ================= 核心配置区 =================
BLACKLIST_DIRS = {
    ".git", ".svn", ".idea", ".vscode",
    "node_modules", "bower_components",
    "__pycache__", "venv", ".venv", "env",
    "dist", "build", "target", "out",
}

MAX_FILE_SIZE_MB = 2
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
# ============================================


def _safe_open_with_default_app(path: str) -> None:
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.call(["open", path])
        else:
            subprocess.call(["xdg-open", path])
    except Exception:
        pass


def _read_text_robust(file_path: str) -> str:
    encodings_to_try = ["utf-8", "utf-8-sig", "gbk", "utf-16", "utf-16-le", "utf-16-be"]
    for enc in encodings_to_try:
        try:
            with open(file_path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeError:
            continue
        except Exception:
            break
    with open(file_path, "rb") as f:
        data = f.read()
    return data.decode("utf-8", errors="replace")


def _is_blacklisted_dirname(name: str) -> bool:
    return name in BLACKLIST_DIRS


def _ext_to_md_lang(ext: str) -> str:
    ext = (ext or "").lower()
    mapping = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".jsx": "jsx",
        ".tsx": "tsx",
        ".json": "json",
        ".yml": "yaml",
        ".yaml": "yaml",
        ".md": "markdown",
        ".txt": "text",
        ".html": "html",
        ".css": "css",
        ".scss": "scss",
        ".xml": "xml",
        ".sh": "bash",
        ".bash": "bash",
        ".zsh": "zsh",
        ".bat": "bat",
        ".ps1": "powershell",
        ".go": "go",
        ".java": "java",
        ".kt": "kotlin",
        ".c": "c",
        ".h": "c",
        ".hpp": "cpp",
        ".hh": "cpp",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".cs": "csharp",
        ".rs": "rust",
        ".php": "php",
        ".rb": "ruby",
        ".sql": "sql",
        ".toml": "toml",
        ".ini": "ini",
        ".cfg": "ini",
        ".dart": "dart",
    }
    return mapping.get(ext, "")


def _escape_code_fence(text: str) -> str:
    # 防止正文里出现 ``` 破坏 Markdown fence
    return text.replace("```", "``\u200b`")


def _ensure_extension(path: str, default_ext: str) -> str:
    path = (path or "").strip()
    if not path:
        return path
    root, ext = os.path.splitext(path)
    if ext:
        return path
    return path + default_ext


def _swap_txt_md_ext(path: str, want_md: bool) -> str:
    """
    如果路径后缀是 .txt 或 .md，则随模式自动切换。
    其他后缀不动（尊重用户手写）。
    """
    path = (path or "").strip()
    if not path:
        return path
    root, ext = os.path.splitext(path)
    ext_l = ext.lower()
    if ext_l not in [".txt", ".md"]:
        return path
    return root + (".md" if want_md else ".txt")


class ExportDialog:
    """
    合并对话框：输出选项 + 保存路径/文件名
    - use_ai_markdown: bool
    - tree_as_md_list: bool
    - output_path: str
    """

    def __init__(self, parent: tk.Tk, initial_dir: str, base_filename_no_ext: str):
        self.parent = parent
        self.initial_dir = initial_dir
        self.base_filename_no_ext = base_filename_no_ext

        self.top = tk.Toplevel(parent)
        self.top.title("导出设置")

        # ✅ 修复：窗口高度在部分系统/缩放下会把底部按钮挤没
        # 先给个更保守的初始大小，再用 req size + minsize 锁住
        self.top.geometry("720x360")
        self.top.minsize(720, 360)
        self.top.resizable(True, True)

        try:
            self.top.attributes("-topmost", True)
        except Exception:
            pass

        self.use_ai_markdown = tk.BooleanVar(value=False)
        self.tree_as_md_list = tk.BooleanVar(value=True)
        self.output_path = tk.StringVar(value=os.path.join(self.initial_dir, f"{self.base_filename_no_ext}.txt"))

        header = (
            "请设置导出格式与保存位置：\n"
            "- 普通文本：更适合人类阅读（.txt）\n"
            "- AI Markdown：更适合投喂模型（.md，正文用 ```lang 包裹）"
        )
        tk.Label(self.top, text=header, justify="left", anchor="w").pack(fill="x", padx=15, pady=(12, 8))

        # 输出模式
        mode_frame = tk.LabelFrame(self.top, text="1) 输出模式", padx=10, pady=8)
        mode_frame.pack(fill="x", padx=15, pady=(0, 10))

        tk.Checkbutton(
            mode_frame,
            text="启用 AI 投喂 Markdown（导出为 .md）",
            variable=self.use_ai_markdown,
            command=self._on_mode_change,
        ).pack(anchor="w")

        self.tree_chk = tk.Checkbutton(
            mode_frame,
            text="目录树也输出为 Markdown（缩进列表）",
            variable=self.tree_as_md_list,
        )
        self.tree_chk.pack(anchor="w", padx=(22, 0), pady=(4, 0))

        # 保存路径
        path_frame = tk.LabelFrame(self.top, text="2) 保存文件", padx=10, pady=8)
        path_frame.pack(fill="x", padx=15, pady=(0, 10))

        row = tk.Frame(path_frame)
        row.pack(fill="x")
        row.grid_columnconfigure(0, weight=1)

        self.path_entry = tk.Entry(row, textvariable=self.output_path)
        self.path_entry.grid(row=0, column=0, sticky="ew")

        tk.Button(row, text="浏览…", width=10, command=self._browse).grid(row=0, column=1, padx=(10, 0))

        hint = tk.Label(
            path_frame,
            text="提示：切换模式会自动把 .txt / .md 后缀同步更新（若当前后缀就是这两种）。",
            anchor="w",
        )
        hint.pack(fill="x", pady=(6, 0))

        # 底部按钮（始终可见）
        btn = tk.Frame(self.top)
        btn.pack(fill="x", padx=15, pady=(8, 12))

        tk.Button(btn, text="取消", width=12, command=self._cancel).pack(side="right")
        tk.Button(btn, text="导出", width=12, command=self._ok).pack(side="right", padx=(0, 10))

        self._cancelled = True
        self.top.protocol("WM_DELETE_WINDOW", self._cancel)

        # 焦点与热键
        self.top.bind("<Escape>", lambda e: self._cancel())
        self.top.bind("<Return>", lambda e: self._ok())

        self.top.grab_set()
        self.top.focus_force()

        self._sync_tree_state()

        # ✅ 再次自适应：根据内容 req size 调整到至少能容纳全部控件
        # 放在构建完控件之后
        self.top.update_idletasks()
        w = max(720, self.top.winfo_reqwidth())
        h = max(360, self.top.winfo_reqheight())
        self.top.geometry(f"{w}x{h}")
        self.top.minsize(w, h)

    def _sync_tree_state(self):
        if self.use_ai_markdown.get():
            self.tree_chk.config(state="normal")
        else:
            self.tree_chk.config(state="disabled")

    def _on_mode_change(self):
        want_md = bool(self.use_ai_markdown.get())
        cur = self.output_path.get()
        self.output_path.set(_swap_txt_md_ext(cur, want_md))
        self._sync_tree_state()

    def _default_ext_and_filetypes(self):
        if self.use_ai_markdown.get():
            return ".md", [("Markdown 文件", "*.md"), ("文本文件", "*.txt"), ("所有文件", "*.*")]
        return ".txt", [("文本文件", "*.txt"), ("所有文件", "*.*")]

    def _browse(self):
        default_ext, filetypes = self._default_ext_and_filetypes()
        default_filename = f"{self.base_filename_no_ext}{default_ext}"
        initialfile = os.path.basename(self.output_path.get().strip()) or default_filename

        chosen = filedialog.asksaveasfilename(
            title="选择保存位置与文件名",
            initialdir=self.initial_dir,
            initialfile=initialfile,
            defaultextension=default_ext,
            filetypes=filetypes,
            parent=self.top,
        )
        if chosen:
            self.output_path.set(chosen)

    def _ok(self):
        path = self.output_path.get().strip()
        if not path:
            messagebox.showwarning("提示", "请先选择保存路径/文件名。", parent=self.top)
            return

        default_ext, _ = self._default_ext_and_filetypes()
        path = _ensure_extension(path, default_ext)
        self.output_path.set(path)

        self._cancelled = False
        self.top.destroy()

    def _cancel(self):
        self._cancelled = True
        self.top.destroy()

    def run(self):
        self.parent.wait_window(self.top)
        if self._cancelled:
            return False, False, False, ""
        use_ai = bool(self.use_ai_markdown.get())
        tree_md = bool(self.tree_as_md_list.get()) if use_ai else False
        out = self.output_path.get().strip()
        return True, use_ai, tree_md, out


class ScanProgressDialog:
    """后台扫描：统计扩展名 -> 文件列表（不建 UI 节点，不卡）。"""

    def __init__(self, parent: tk.Tk, folder_path: str):
        self.parent = parent
        self.folder_path = folder_path

        self.top = tk.Toplevel(parent)
        self.top.title("扫描中…（不会卡）")
        self.top.geometry("520x160")
        self.top.resizable(False, False)

        try:
            self.top.attributes("-topmost", True)
        except Exception:
            pass

        self.label = tk.Label(self.top, text="正在扫描文件与扩展名统计…", anchor="w", justify="left")
        self.label.pack(fill="x", padx=15, pady=(15, 6))

        self.detail = tk.Label(self.top, text="已扫描：0 个文件", anchor="w", justify="left")
        self.detail.pack(fill="x", padx=15, pady=4)

        self.pb = ttk.Progressbar(self.top, mode="indeterminate")
        self.pb.pack(fill="x", padx=15, pady=(8, 10))
        self.pb.start(12)

        btn_frame = tk.Frame(self.top)
        btn_frame.pack(fill="x", padx=15, pady=(0, 12))
        self.cancel_btn = tk.Button(btn_frame, text="取消扫描", command=self.cancel)
        self.cancel_btn.pack(side="right")

        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._done = False
        self._cancelled = False

        self.ext_map: dict[str, list[str]] = {}
        self.total_files: int = 0
        self.total_dirs: int = 0

        self.top.protocol("WM_DELETE_WINDOW", self.cancel)

        self._t = threading.Thread(target=self._worker, daemon=True)
        self._t.start()
        self._poll()

    def cancel(self):
        self._cancelled = True
        self._stop.set()

    def _worker(self):
        try:
            for root_dir, dirs, files in os.walk(self.folder_path):
                if self._stop.is_set():
                    break

                dirs[:] = [d for d in dirs if not _is_blacklisted_dirname(d)]
                self.total_dirs += 1

                for f in files:
                    if self._stop.is_set():
                        break
                    self.total_files += 1
                    file_path = os.path.join(root_dir, f)

                    ext = os.path.splitext(f)[1].lower()
                    self.ext_map.setdefault(ext, []).append(file_path)

                    if self.total_files % 250 == 0:
                        self._q.put(("progress", self.total_files, self.total_dirs))

            self._q.put(("done", self.total_files, self.total_dirs))
        except Exception as e:
            self._q.put(("error", str(e)))

    def _poll(self):
        try:
            while True:
                msg = self._q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    files_n, dirs_n = msg[1], msg[2]
                    self.detail.config(text=f"已扫描：{files_n} 个文件，{dirs_n} 个目录（黑名单已跳过）")
                elif kind == "done":
                    files_n, dirs_n = msg[1], msg[2]
                    self.detail.config(text=f"扫描完成：{files_n} 个文件，{dirs_n} 个目录")
                    self._done = True
                    self.pb.stop()
                    self.top.after(120, self.top.destroy)
                elif kind == "error":
                    self.pb.stop()
                    self._done = True
                    messagebox.showerror("扫描失败", f"扫描过程中发生错误：\n{msg[1]}", parent=self.top)
                    self.top.destroy()
        except queue.Empty:
            pass

        if not self._done:
            self.top.after(80, self._poll)

    def run(self):
        self.parent.wait_window(self.top)
        return (not self._cancelled) and self._done, self.ext_map, self.total_files


class AdvancedTreeSelectorLazy:
    """
    懒加载选择器（无搜索）：
    - 展开目录时才加载
    - 扩展名批量选择对未加载文件也生效（ext_desired_state）
    - 目录三态：[√]/[ ]/[-]
    - 复制当前选中路径（多选多行）
    """
    PREFIX_CHECKED = "[√] "
    PREFIX_UNCHECKED = "[ ] "
    PREFIX_PARTIAL = "[-] "
    DUMMY_CHILD_TEXT = "__DUMMY__"

    def __init__(self, parent: tk.Tk, folder_path: str, ext_map: dict[str, list[str]], total_files: int):
        self.parent = parent
        self.folder_path = folder_path
        self.ext_map = ext_map
        self.total_files = total_files

        self.top = tk.Toplevel(parent)
        self.top.title("高级选择：懒加载目录树")
        self.top.geometry("980x720")

        try:
            self.top.attributes("-topmost", True)
        except Exception:
            pass

        self._states: dict[str, bool | None] = {}
        self._is_dir: set[str] = set()
        self._loaded_dir: set[str] = set()
        self._file_set: set[str] = set()
        self.ext_desired_state: dict[str, bool] = {}

        self.selected_file_paths: list[str] = []
        self.is_cancelled = True

        info = (
            f"扫描统计：共 {self.total_files} 个文件。\n"
            f"提示：目录树为懒加载（展开才读取），大仓库不会卡。"
        )
        tk.Label(self.top, text=info, justify="left", anchor="w").pack(fill="x", padx=15, pady=(12, 8))

        self.ext_frame_container = tk.LabelFrame(self.top, text="1) 文件类型批量选择", padx=6, pady=6)
        self.ext_frame_container.pack(fill="x", padx=15, pady=(0, 10))

        self.ext_canvas = tk.Canvas(self.ext_frame_container, height=110)
        self.ext_v_scroll = ttk.Scrollbar(self.ext_frame_container, orient="vertical", command=self.ext_canvas.yview)
        self.inner_ext_frame = tk.Frame(self.ext_canvas)
        self.inner_ext_frame.bind("<Configure>", lambda e: self.ext_canvas.configure(scrollregion=self.ext_canvas.bbox("all")))
        self.ext_canvas.create_window((0, 0), window=self.inner_ext_frame, anchor="nw")
        self.ext_canvas.configure(yscrollcommand=self.ext_v_scroll.set)
        self.ext_canvas.pack(side="left", fill="both", expand=True)
        self.ext_v_scroll.pack(side="right", fill="y")

        file_frame = tk.LabelFrame(self.top, text="2) 树状目录（点击切换；展开才加载）", padx=6, pady=6)
        file_frame.pack(fill="both", expand=True, padx=15, pady=8)

        tools = tk.Frame(file_frame)
        tools.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        tools.grid_columnconfigure(0, weight=1)
        tk.Button(tools, text="复制当前选中路径", command=self.copy_selected_paths).pack(side="right")

        v_scrollbar = ttk.Scrollbar(file_frame, orient="vertical")
        h_scrollbar = ttk.Scrollbar(file_frame, orient="horizontal")
        self.tree = ttk.Treeview(
            file_frame,
            show="tree",
            yscrollcommand=v_scrollbar.set,
            xscrollcommand=h_scrollbar.set,
            selectmode="extended",
        )
        v_scrollbar.config(command=self.tree.yview)
        h_scrollbar.config(command=self.tree.xview)

        self.tree.grid(row=1, column=0, sticky="nsew")
        v_scrollbar.grid(row=1, column=1, sticky="ns")
        h_scrollbar.grid(row=2, column=0, sticky="ew")

        file_frame.grid_rowconfigure(1, weight=1)
        file_frame.grid_columnconfigure(0, weight=1)

        self.tree.bind("<<TreeviewOpen>>", self.on_open_dir)
        self.tree.bind("<ButtonRelease-1>", self.on_tree_click)

        btn_frame = tk.Frame(self.top)
        btn_frame.pack(pady=(0, 12))
        tk.Button(btn_frame, text="确定生成", command=self.on_ok, width=14).pack(side="left", padx=25)
        tk.Button(btn_frame, text="取消", command=self.on_cancel, width=14).pack(side="right", padx=25)

        self.top.protocol("WM_DELETE_WINDOW", self.on_cancel)
        self.top.bind("<Escape>", lambda e: self.on_cancel())
        self.top.grab_set()
        self.top.focus_force()

        self._ext_vars: dict[str, tk.BooleanVar] = {}
        self.build_ext_checkboxes()
        self.build_root()

    def copy_selected_paths(self):
        sels = list(self.tree.selection())
        if not sels:
            messagebox.showinfo("提示", "请先在目录树中选中一个或多个文件/目录，再复制路径。", parent=self.top)
            return

        paths = []
        for s in sels:
            if not self.tree.exists(s):
                continue
            if self.tree.item(s, "text") == self.DUMMY_CHILD_TEXT:
                continue
            paths.append(s)

        if not paths:
            messagebox.showinfo("提示", "当前选中的项无法复制。", parent=self.top)
            return

        text = "\n".join(paths)
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(text)
            self.top.update()
            messagebox.showinfo("已复制", f"已复制 {len(paths)} 条路径到剪贴板。", parent=self.top)
        except Exception as e:
            messagebox.showerror("复制失败", f"复制到剪贴板失败：\n{e}", parent=self.top)

    def _clean_name(self, text: str) -> str:
        if text.startswith("[") and len(text) >= 4:
            return text[4:]
        return text

    def _render_prefix(self, state: bool | None) -> str:
        if state is True:
            return self.PREFIX_CHECKED
        if state is False:
            return self.PREFIX_UNCHECKED
        return self.PREFIX_PARTIAL

    def _apply_text_prefix(self, item_id: str) -> None:
        text = self.tree.item(item_id, "text")
        clean = self._clean_name(text)
        state = self._states.get(item_id, True)
        self.tree.item(item_id, text=self._render_prefix(state) + clean)

    def _set_leaf_state(self, item_id: str, state: bool) -> None:
        self._states[item_id] = state
        self._apply_text_prefix(item_id)

    def _compute_parent_state(self, parent_id: str) -> bool | None:
        children = self.tree.get_children(parent_id)
        if not children:
            return self._states.get(parent_id, True)

        states = [self._states.get(c, True) for c in children if self.tree.item(c, "text") != self.DUMMY_CHILD_TEXT]
        if not states:
            return self._states.get(parent_id, True)
        if any(s is None for s in states):
            return None
        if all(s is True for s in states):
            return True
        if all(s is False for s in states):
            return False
        return None

    def _update_ancestors(self, item_id: str) -> None:
        parent = self.tree.parent(item_id)
        while parent:
            self._states[parent] = self._compute_parent_state(parent)
            self._apply_text_prefix(parent)
            parent = self.tree.parent(parent)

    def build_ext_checkboxes(self) -> None:
        unique_exts = sorted(list(self.ext_map.keys()))
        columns = 6
        for i, ext in enumerate(unique_exts):
            var = tk.BooleanVar(value=True)
            self._ext_vars[ext] = var
            display_text = ext if ext != "" else "[无后缀]"
            chk = tk.Checkbutton(
                self.inner_ext_frame,
                text=display_text,
                variable=var,
                command=lambda e=ext, v=var: self.on_ext_toggle(e, v),
            )
            chk.grid(row=i // columns, column=i % columns, sticky="w", padx=10, pady=2)

    def on_ext_toggle(self, ext: str, var: tk.BooleanVar) -> None:
        target_state = bool(var.get())
        self.ext_desired_state[ext] = target_state

        for fp in self.ext_map.get(ext, []):
            if fp in self._file_set:
                self._set_leaf_state(fp, target_state)
                self._update_ancestors(fp)

    def build_root(self) -> None:
        root_name = os.path.basename(self.folder_path) or self.folder_path
        self.tree.insert("", "end", iid=self.folder_path, text=self.PREFIX_CHECKED + root_name, open=True)
        self._states[self.folder_path] = True
        self._is_dir.add(self.folder_path)

        self._insert_dummy(self.folder_path)
        self._load_dir_children(self.folder_path)

    def _insert_dummy(self, dir_id: str) -> None:
        if not self.tree.get_children(dir_id):
            dummy_iid = f"{dir_id}::DUMMY"
            self.tree.insert(dir_id, "end", iid=dummy_iid, text=self.DUMMY_CHILD_TEXT)

    def on_open_dir(self, event) -> None:
        item_id = self.tree.focus()
        if not item_id:
            return
        if item_id in self._is_dir and item_id not in self._loaded_dir:
            self._load_dir_children(item_id)

    def _load_dir_children(self, dir_path: str) -> None:
        for c in list(self.tree.get_children(dir_path)):
            if self.tree.item(c, "text") == self.DUMMY_CHILD_TEXT:
                self.tree.delete(c)

        try:
            entries = list(os.scandir(dir_path))
        except Exception:
            self._loaded_dir.add(dir_path)
            return

        dirs = []
        files = []
        for e in entries:
            name = e.name
            if e.is_dir(follow_symlinks=False):
                if _is_blacklisted_dirname(name):
                    continue
                dirs.append(e)
            else:
                files.append(e)

        dirs.sort(key=lambda x: x.name.lower())
        files.sort(key=lambda x: x.name.lower())

        parent_state = self._states.get(dir_path, True)
        default_child_state = True if parent_state is None else bool(parent_state)

        for d in dirs:
            p = os.path.join(dir_path, d.name)
            if self.tree.exists(p):
                continue
            self.tree.insert(
                dir_path, "end", iid=p,
                text=self._render_prefix(default_child_state) + f"{d.name}/",
                open=False
            )
            self._states[p] = default_child_state
            self._is_dir.add(p)
            self._insert_dummy(p)

        for f in files:
            p = os.path.join(dir_path, f.name)
            if self.tree.exists(p):
                continue
            self.tree.insert(dir_path, "end", iid=p, text=self._render_prefix(default_child_state) + f.name)
            self._file_set.add(p)

            ext = os.path.splitext(f.name)[1].lower()
            if ext in self.ext_desired_state:
                self._states[p] = self.ext_desired_state[ext]
            else:
                self._states[p] = default_child_state
            self._apply_text_prefix(p)

        self._loaded_dir.add(dir_path)
        self._states[dir_path] = self._compute_parent_state(dir_path)
        self._apply_text_prefix(dir_path)
        self._update_ancestors(dir_path)

    def on_tree_click(self, event) -> None:
        if self.tree.identify("element", event.x, event.y) == "Treeitem.indicator":
            return
        item_id = self.tree.identify_row(event.y)
        if not item_id:
            return
        if self.tree.item(item_id, "text") == self.DUMMY_CHILD_TEXT:
            return

        current_state = self._states.get(item_id, True)
        new_state = False if current_state is True else True

        if item_id in self._is_dir:
            if item_id not in self._loaded_dir:
                self._load_dir_children(item_id)
            self._cascade_set(item_id, new_state)
        else:
            self._set_leaf_state(item_id, new_state)

        self._update_ancestors(item_id)

    def _cascade_set(self, item_id: str, state: bool) -> None:
        self._states[item_id] = state
        self._apply_text_prefix(item_id)

        if item_id in self._is_dir and item_id not in self._loaded_dir:
            return

        for child in self.tree.get_children(item_id):
            if self.tree.item(child, "text") == self.DUMMY_CHILD_TEXT:
                continue
            self._cascade_set(child, state)

    def _collect_selected_files_from_scan(self) -> list[str]:
        selected: list[str] = []
        loaded_override = {fp: (self._states.get(fp, True) is True) for fp in self._file_set}

        for ext, files in self.ext_map.items():
            desired = self.ext_desired_state.get(ext, None)
            for fp in files:
                if fp in loaded_override:
                    if loaded_override[fp]:
                        selected.append(fp)
                else:
                    if desired is None:
                        selected.append(fp)
                    else:
                        if desired:
                            selected.append(fp)

        uniq = []
        seen = set()
        for p in selected:
            if p in seen:
                continue
            seen.add(p)
            if os.path.isfile(p):
                uniq.append(p)
        return uniq

    def run(self):
        self.parent.wait_window(self.top)
        return self.selected_file_paths, self.is_cancelled

    def on_ok(self) -> None:
        self.selected_file_paths = self._collect_selected_files_from_scan()
        if not self.selected_file_paths:
            messagebox.showwarning("提示", "您至少需要勾选一个具体的文件！", parent=self.top)
            return
        self.is_cancelled = False
        self.top.destroy()

    def on_cancel(self) -> None:
        self.is_cancelled = True
        self.selected_file_paths = []
        self.top.destroy()


class MergeProgressDialog:
    def __init__(self, parent: tk.Tk, title: str, total_steps: int):
        self.parent = parent
        self.total_steps = max(1, total_steps)

        self.top = tk.Toplevel(parent)
        self.top.title(title)
        self.top.geometry("560x180")
        self.top.resizable(False, False)

        try:
            self.top.attributes("-topmost", True)
        except Exception:
            pass

        self.label = tk.Label(self.top, text="正在合并写入，请稍候…", anchor="w", justify="left")
        self.label.pack(fill="x", padx=15, pady=(15, 8))

        self.detail = tk.Label(self.top, text=f"0 / {self.total_steps}", anchor="w", justify="left")
        self.detail.pack(fill="x", padx=15, pady=4)

        self.pb = ttk.Progressbar(self.top, mode="determinate", maximum=self.total_steps)
        self.pb.pack(fill="x", padx=15, pady=(8, 10))

        self._q: queue.Queue = queue.Queue()
        self._done = False
        self._error: str | None = None

        self.top.protocol("WM_DELETE_WINDOW", lambda: None)
        self._poll()

    def update_progress(self, n: int, text: str | None = None):
        self._q.put(("progress", n, text))

    def finish(self):
        self._q.put(("done",))

    def fail(self, err: str):
        self._q.put(("error", err))

    def _poll(self):
        try:
            while True:
                msg = self._q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    n = msg[1]
                    text = msg[2]
                    self.pb["value"] = min(self.total_steps, n)
                    self.detail.config(text=f"{min(self.total_steps, n)} / {self.total_steps}")
                    if text:
                        self.label.config(text=text)
                elif kind == "done":
                    self._done = True
                    self.top.after(120, self.top.destroy)
                elif kind == "error":
                    self._done = True
                    self._error = msg[1]
                    self.top.after(120, self.top.destroy)
        except queue.Empty:
            pass

        if not self._done:
            self.top.after(80, self._poll)

    def run(self):
        self.parent.wait_window(self.top)
        return self._error


def _build_tree_human(folder_path: str, selected_paths_set: set[str]) -> str:
    lines: list[str] = []
    lines.append("============================================================\n")
    lines.append("               项目完整目录树 (仅含非黑名单目录)              \n")
    lines.append("============================================================\n\n")

    base_name = os.path.basename(folder_path) or folder_path
    lines.append(f"{base_name}/\n")

    for root_dir, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if not _is_blacklisted_dirname(d)]
        rel_dir = os.path.relpath(root_dir, folder_path)
        level = 0 if rel_dir == "." else len(rel_dir.split(os.sep))
        indent = "    " * level

        if root_dir != folder_path:
            lines.append(f"{indent}|-- {os.path.basename(root_dir)}/\n")

        sub_indent = "    " * (level + 1)
        for file in sorted(files, key=lambda x: x.lower()):
            abs_path = os.path.join(root_dir, file)
            mark = " [*]" if abs_path in selected_paths_set else ""
            lines.append(f"{sub_indent}|-- {file}{mark}\n")

    return "".join(lines)


def _build_tree_markdown_list(folder_path: str, selected_paths_set: set[str]) -> str:
    base_name = os.path.basename(folder_path) or folder_path
    lines: list[str] = []
    lines.append("## 项目目录树\n\n")
    lines.append(f"- {base_name}/\n")

    for root_dir, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if not _is_blacklisted_dirname(d)]
        rel_dir = os.path.relpath(root_dir, folder_path)
        level = 0 if rel_dir == "." else len(rel_dir.split(os.sep))

        if root_dir != folder_path:
            indent = "  " * level
            lines.append(f"{indent}- {os.path.basename(root_dir)}/\n")

        sub_indent = "  " * (level + 1)
        for file in sorted(files, key=lambda x: x.lower()):
            abs_path = os.path.join(root_dir, file)
            mark = " [*]" if abs_path in selected_paths_set else ""
            lines.append(f"{sub_indent}- {file}{mark}\n")

    lines.append("\n")
    return "".join(lines)


def _write_output_file(
    folder_path: str,
    selected_paths: list[str],
    output_filename: str,
    use_ai_markdown: bool,
    tree_as_md_list: bool,
    progress: MergeProgressDialog | None = None,
):
    selected_paths_set = set(selected_paths)

    with open(output_filename, "w", encoding="utf-8") as outfile:
        if use_ai_markdown:
            outfile.write("# 项目提取（AI 投喂版）\n\n")
            outfile.write(f"- 选中文件数：**{len(selected_paths_set)}**\n")
            outfile.write(f"- 目录黑名单：{len(BLACKLIST_DIRS)} 类\n")
            outfile.write(f"- 超大文件阈值：{MAX_FILE_SIZE_MB}MB（超出则跳过正文）\n\n")
        else:
            outfile.write("============================================================\n")
            outfile.write(f"提取声明：本次项目扫描到 {len(selected_paths_set)} 个被选中文件。\n")
            outfile.write(f"（注1：已自动跳过 {len(BLACKLIST_DIRS)} 种系统/依赖冗余文件夹）\n")
            outfile.write(f"（注2：为防止卡死，超过 {MAX_FILE_SIZE_MB}MB 的超大文件将只保留文件名，不提取正文）\n")
            outfile.write("============================================================\n\n")

        if use_ai_markdown and tree_as_md_list:
            outfile.write(_build_tree_markdown_list(folder_path, selected_paths_set))
        else:
            outfile.write(_build_tree_human(folder_path, selected_paths_set))

        if use_ai_markdown:
            outfile.write("\n---\n\n")
            outfile.write(f"# 文件正文（{len(selected_paths_set)}）\n\n")
        else:
            outfile.write("\n\n" + "▼" * 60 + "\n")
            outfile.write(f"           以上为完整目录，以下为提取的 {len(selected_paths_set)} 个文件正文           \n")
            outfile.write("▼" * 60 + "\n\n\n")

        for idx, file_path in enumerate(sorted(selected_paths_set), start=1):
            if progress:
                progress.update_progress(idx - 1, f"正在写入：{os.path.basename(file_path)}")

            file_name = os.path.basename(file_path)
            rel_path = os.path.relpath(file_path, folder_path)

            if use_ai_markdown:
                outfile.write(f"## {file_name}\n\n")
                outfile.write(f"- 路径：`{rel_path}`\n\n")
            else:
                outfile.write("=" * 60 + "\n")
                outfile.write(f"文件名称: {file_name}\n")
                outfile.write(f"文件路径: {file_path}\n")
                outfile.write("=" * 60 + "\n\n")

            try:
                file_size = os.path.getsize(file_path)
                if file_size > MAX_FILE_SIZE_BYTES:
                    size_in_mb = file_size / (1024 * 1024)
                    msg = f"注意：该文件体积为 {size_in_mb:.2f} MB，超过 {MAX_FILE_SIZE_MB} MB 阈值，已跳过正文提取。"
                    if use_ai_markdown:
                        outfile.write(f"> {msg}\n\n")
                    else:
                        outfile.write(f"[{msg}]\n\n")
                    continue
            except Exception as e:
                msg = f"无法获取文件大小: {e}"
                if use_ai_markdown:
                    outfile.write(f"> {msg}\n\n")
                else:
                    outfile.write(f"[{msg}]\n\n")
                continue

            try:
                text = _read_text_robust(file_path)
                if use_ai_markdown:
                    ext = os.path.splitext(file_name)[1].lower()
                    lang = _ext_to_md_lang(ext)
                    safe_text = _escape_code_fence(text)
                    if lang:
                        outfile.write(f"```{lang}\n{safe_text}\n```\n\n")
                    else:
                        outfile.write(f"```\n{safe_text}\n```\n\n")
                else:
                    outfile.write(text + "\n\n")
            except Exception as e:
                msg = f"无法读取内容: {e}"
                if use_ai_markdown:
                    outfile.write(f"> {msg}\n\n")
                else:
                    outfile.write(f"[{msg}]\n\n")

        if progress:
            progress.update_progress(len(selected_paths_set), "写入完成，正在收尾…")


def merge_files_to_notepad() -> None:
    root = tk.Tk()
    root.withdraw()

    try:
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass

        folder_path = filedialog.askdirectory(title="请选择你要扫描的文件夹", parent=root)
        if not folder_path:
            return

        scan = ScanProgressDialog(root, folder_path)
        ok, ext_map, total_files = scan.run()
        if not ok:
            return
        if total_files == 0:
            messagebox.showinfo("提示", "该文件夹（剔除黑名单后）没有发现任何文件。", parent=root)
            return

        selector = AdvancedTreeSelectorLazy(
            root,
            folder_path,
            ext_map=ext_map,
            total_files=total_files,
        )
        selected_paths, is_cancelled = selector.run()
        if is_cancelled or not selected_paths:
            return

        folder_name = os.path.basename(folder_path) or "合并结果"
        export = ExportDialog(root, initial_dir=folder_path, base_filename_no_ext=folder_name)
        ok_export, use_ai_markdown, tree_as_md_list, output_filename = export.run()
        if not ok_export or not output_filename:
            return

        progress = MergeProgressDialog(root, "合并中…（不会卡）", total_steps=len(selected_paths))

        def worker():
            try:
                _write_output_file(
                    folder_path,
                    selected_paths,
                    output_filename,
                    use_ai_markdown=use_ai_markdown,
                    tree_as_md_list=tree_as_md_list,
                    progress=progress,
                )
                progress.finish()
            except Exception as e:
                progress.fail(f"{e}\n\n{traceback.format_exc()}")

        t = threading.Thread(target=worker, daemon=True)
        t.start()

        err = progress.run()
        if err:
            messagebox.showerror("合并失败", f"合并过程中发生错误：\n{err}", parent=root)
            return

        messagebox.showinfo("完成", f"处理完成！文件已成功保存在：\n{output_filename}", parent=root)
        _safe_open_with_default_app(output_filename)

    finally:
        try:
            root.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        merge_files_to_notepad()
    except Exception:
        traceback.print_exc()
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("错误", "程序运行中遇到了未知错误，详情请查看控制台输出。", parent=r)
            r.destroy()
        except Exception:
            pass