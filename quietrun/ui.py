"""Chinese Windows desktop. All widgets live on the main thread."""

from __future__ import annotations

import ctypes
import json
import os
import queue
import sys
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from . import __version__
from .artifacts import COUNT, SIZE
from .detection import valid_target, process_names
from .worker import Worker

BG = '#f3f6fa'
INK = '#14283d'
MUTE = '#52667c'
LINE = '#dfe6ef'
BLUE = '#2657d6'
LIGHT = '#eaf0ff'
TEAL = '#00796a'
WHITE = '#ffffff'
AMBER = '#a55408'
COLORS = {'保护': BLUE, '保留': '#71839d', '候选': '#079987'}


def amount(size):
    if size < 1024:
        return f'{size} B'
    if size < 1024**2:
        return f'{size/1024:,.1f} KiB'
    return f'{size/1024**2:,.2f} MiB'


def shorten(text, max_length=30):
    return text if len(text) <= max_length else text[:max_length-1] + '…'


class Window:
    def __init__(self, root, directory, source=process_names):
        self.root = root
        self.worker = Worker(directory, source)
        self.snap = None
        self.filter = '全部'
        self.rows = []
        self.closing = False
        self.preview_pending = False
        self.failed = ''
        self.history = []
        self.scale = max(0.8, min(root.winfo_fpixels('1i') / 96,
                                  root.winfo_screenwidth()/925, root.winfo_screenheight()/722))
        u = self.u
        root.title('QuietRun  ·  工作区')
        root.configure(bg=BG)
        root.geometry(f'{u(1000)}x{u(738 if root.winfo_screenheight()/self.scale > 815 else 630)}')
        root.minsize(u(888), u(626))
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<F5>', lambda _: self.send('scan'))
        root.bind('<Control-p>', lambda _: self.activate())
        root.bind('<Control-P>', lambda _: self.activate())
        self.setup_style()
        self.header()
        top = tk.Frame(root, bg=BG)
        top.pack(fill='x', padx=u(24), pady=(u(20), u(14)))
        top.columnconfigure(0, weight=1)
        top.columnconfigure(1, minsize=u(316))
        self.task_card(top)
        self.avoidance(top)
        self.footer = self.label(root, '仅统计本次示例任务和共享检查点   ·   不会删除文件', 12, MUTE)
        self.footer.pack(side='bottom', anchor='w', padx=u(26), pady=u(10))
        self.storage()
        self.worker.start()
        self.poll()

    def u(self, pixels):
        return round(pixels * self.scale)

    def font(self, size, bold=False, latin=False):
        return ('Segoe UI' if latin else 'Microsoft YaHei UI', -self.u(size), 'bold' if bold else 'normal')

    def label(self, parent, text, size=14, color=INK, bold=False, **kw):
        kw.setdefault('bg', parent['bg'])
        return tk.Label(parent, text=text, font=self.font(size, bold), fg=color,
                        borderwidth=0, padx=0, pady=0, **kw)

    def button(self, parent, text, cmd, primary=False, **kw):
        bg, fg = (BLUE, WHITE) if primary else (LIGHT, BLUE)
        kw.setdefault('padx', self.u(14))
        widget = tk.Button(parent, text=text, command=cmd, font=self.font(13, True), cursor='hand2',
                           fg=fg, bg=bg, activeforeground=fg, activebackground='#1c44b0' if primary else '#dbe6ff',
                           relief='flat', borderwidth=0, pady=self.u(7), takefocus=True, **kw)
        widget.bind('<Return>', lambda _: widget.invoke())
        return widget

    def card(self, parent):
        return tk.Frame(parent, bg=WHITE, highlightbackground=LINE, highlightthickness=1)

    def setup_style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('Treeview', background=WHITE, fieldbackground=WHITE, foreground=INK,
                        font=self.font(13), rowheight=self.u(32), borderwidth=0, relief='flat')
        style.layout('Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])
        style.map('Treeview', background=[('selected', '#dae7ff')], foreground=[('selected', INK)])
        style.configure('Treeview.Heading', font=self.font(12, True), background=BG, foreground=MUTE,
                        relief='flat', borderwidth=0, padding=(self.u(4), self.u(6)))
        style.map('Treeview.Heading', background=[('active', BG)])
        style.configure('TCombobox', bordercolor=LINE, arrowcolor=MUTE, padding=self.u(6))
        style.map('TCombobox', fieldbackground=[('readonly', WHITE)], foreground=[('readonly', INK)])
        self.root.option_add('*TCombobox*Listbox.font', self.font(13))

    def header(self):
        u = self.u
        head = tk.Frame(self.root, bg=WHITE, height=u(64))
        head.pack(fill='x')
        head.pack_propagate(False)
        logo = tk.Canvas(head, width=u(36), height=u(36), bg=BLUE, highlightthickness=0)
        logo.pack(side='left', padx=(u(24), u(10)))
        logo.create_oval(u(7), u(7), u(27), u(27), outline=WHITE, width=u(3))
        logo.create_line(u(21), u(21), u(29), u(29), fill=WHITE, width=u(3), capstyle='round')
        logo.create_line(u(15), u(15), u(15), u(19), fill=WHITE, width=u(2))
        logo.create_line(u(19), u(15), u(19), u(19), fill=WHITE, width=u(2))
        tk.Label(head, text='QuietRun', fg=INK, bg=WHITE, font=self.font(23, True, True)).pack(side='left')
        self.label(head, '工作区', 14, MUTE).pack(side='left', padx=u(14))
        self.label(head, '●  本地运行', 12, TEAL, True).pack(side='right', padx=(u(18), u(24)))
        self.combo = ttk.Combobox(head, state='disabled', width=20, font=self.font(13))
        self.combo.set('当前任务')
        self.combo.pack(side='right')
        self.combo.bind('<<ComboboxSelected>>', lambda _: self.send('select', self.history[self.combo.current()]))
        tk.Frame(self.root, bg=LINE, height=1).pack(fill='x')

    def task_card(self, parent):
        u = self.u
        card = self.card(parent)
        card.grid(row=0, column=0, sticky='nsew', padx=(0, u(14)))
        card.columnconfigure(1, weight=1)
        self.ring = tk.Canvas(card, bg=WHITE, height=u(155), width=u(155), highlightthickness=0)
        self.ring.grid(row=0, column=0, padx=(u(20), u(20)), pady=u(21))
        info = tk.Frame(card, bg=WHITE)
        info.grid(row=0, column=1, sticky='ew', padx=(0, u(16)))
        heading = tk.Frame(info, bg=WHITE)
        heading.pack(anchor='w')
        self.label(heading, '分片合并示例', 19, INK, True).pack(side='left')
        self.badge = self.label(heading, '准备中', 12, BLUE, True, bg=LIGHT)
        self.badge.pack(side='left', padx=u(12), ipadx=u(9), ipady=u(3))
        self.progress = self.label(info, '正在载入本地检查点', 14, INK)
        self.progress.pack(anchor='w', pady=(u(9), u(4)))
        self.reason = self.label(info, '', 13, MUTE, anchor='nw', justify='left', height=2, wraplength=u(303))
        self.reason.pack(anchor='w', fill='x')
        self.reason.bind('<Configure>', lambda event: self.reason.configure(wraplength=max(100,event.width-4)))
        actions = tk.Frame(info, bg=WHITE)
        actions.pack(anchor='w', pady=(u(8), 0))
        self.primary = self.button(actions, '开始示例任务', self.activate, True, state='disabled')
        self.primary.pack(side='left')
        self.details = self.button(actions, '查看原因', self.show_reason)
        self.draw_ring(0, BLUE)

    def draw_ring(self, done, color):
        r, u = self.ring, self.u
        r.delete('all')
        box = [u(i) for i in (10, 10, 145, 145)]
        r.create_oval(*box, outline='#e8eef7', width=u(11))
        if done == COUNT:
            r.create_oval(*box, outline=color, width=u(11))
        elif done:
            r.create_arc(*box, start=90, extent=-360*done/COUNT, outline=color, width=u(11), style='arc')
        r.create_text(u(77), u(66), text=f'{done/COUNT:.0%}', fill=INK, font=self.font(33, True, True))
        r.create_text(u(77), u(100), text='批次进度', fill=MUTE, font=self.font(12))

    def avoidance(self, parent):
        u = self.u
        card = self.card(parent)
        card.grid(row=0, column=1, sticky='nsew')
        self.label(card, '游戏避让', 17, INK, True).pack(anchor='w', padx=u(19), pady=(u(16), u(8)))
        self.switches = {}
        for key, text in [('detection', '自动检测'), ('simulation', '模拟游戏中')]:
            row = tk.Frame(card, bg=WHITE)
            row.pack(fill='x', padx=u(19), pady=u(4))
            self.label(row, text, 14, INK, True).pack(side='left')
            switch = self.button(row, '关闭', lambda k=key: self.toggle(k), padx=0, width=6)
            switch.configure(pady=u(3))
            switch.pack(side='right')
            self.switches[key] = switch
            if key == 'detection':
                meta = tk.Frame(card, bg=WHITE)
                meta.pack(fill='x', padx=u(19))
                self.change = self.button(meta, '更改', self.configure_target, padx=u(5))
                self.change.configure(pady=0, bg=WHITE, font=self.font(12))
                self.change.pack(side='right')
                self.signal = self.label(meta, 'Overwatch.exe', 12, MUTE)
                self.signal.pack(side='left')
                tk.Frame(card, bg=LINE, height=1).pack(fill='x', padx=u(19), pady=(u(12), u(6)))
        self.label(card, '游戏退出后冷却 3 秒，手动暂停优先', 12, MUTE).pack(anchor='w', padx=u(19), pady=(0,u(13)))

    def storage(self):
        u = self.u
        card = self.card(self.root)
        card.pack(fill='both', expand=True, padx=u(24))
        head = tk.Frame(card, bg=WHITE)
        head.pack(fill='x', padx=u(20), pady=(u(14), u(9)))
        self.label(head, '空间分析', 17, INK, True).pack(side='left')
        self.total = self.label(head, '', 13, MUTE)
        self.total.pack(side='left', padx=u(12))
        self.preview = self.button(head, '回收预演', self.preview_only)
        self.preview.pack(side='right')
        self.refresh = self.button(head, '重新核验', lambda: self.send('scan'))
        self.refresh.configure(bg=WHITE)
        self.refresh.pack(side='right', padx=u(8))
        self.bar = tk.Canvas(card, height=u(9), bg=BG, highlightthickness=0)
        self.bar.pack(fill='x', padx=u(20))
        self.bar.bind('<Configure>', lambda _: self.draw_bar())
        filters = tk.Frame(card, bg=WHITE)
        filters.pack(fill='x', padx=u(20), pady=u(10))
        self.tabs = {}
        for cat in ['全部', *COLORS]:
            b = self.button(filters, cat, lambda c=cat: self.select(c), padx=u(9))
            b.configure(pady=u(4), font=self.font(13))
            b.pack(side='left', padx=(0,u(9)))
            self.tabs[cat] = b
        wrap = tk.Frame(card, bg=WHITE)
        wrap.pack(fill='both', expand=True, padx=u(16), pady=(0, u(5)))
        cols = ('file', 'size', 'state', 'reason')
        tree = self.tree = ttk.Treeview(wrap, columns=cols, show='headings', selectmode='browse', height=3)
        for col, caption, width, anchor in zip(cols, ('文件名', '大小', '状态', '判定依据'),
                                               (245, 110, 124, 250), ('w', 'e', 'center', 'w')):
            tree.heading(col, text=caption, anchor=anchor)
            tree.column(col, width=u(width), minwidth=u(65), anchor=anchor, stretch=col in ('file','reason'))
        scroll = ttk.Scrollbar(wrap, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        tree.pack(side='left', fill='both', expand=True)
        tree.tag_configure('stripe', background='#f8fafe')
        tree.tag_configure('候选', foreground=TEAL)
        tree.bind('<Double-1>', self.show_file)
        tree.bind('<Return>', self.show_file)
        self.note = self.label(card, '', 12, MUTE, anchor='w')
        self.note.pack(fill='x', padx=u(20), pady=(u(3),u(10)))

    def draw_bar(self):
        self.bar.delete('all')
        if not self.snap:
            return
        total, width, pos = max(self.snap.size(), 1), self.bar.winfo_width(), 0
        for category, color in COLORS.items():
            n = self.snap.size(category)
            if n:
                right = pos + n / total * width
                self.bar.create_rectangle(pos, 0, right, self.u(9), fill=color, outline='')
                pos = right

    def select(self, category):
        self.filter = category
        if not self.snap:
            return
        snap = self.snap
        labels = {'保护':'受保护', '保留':'保留', '候选':'回收候选'}
        for key, btn in self.tabs.items():
            caption = f'全部  {len(snap.files)}' if key == '全部' else f'●  {labels[key]}  {amount(snap.size(key))}'
            btn.configure(text=caption, fg=COLORS.get(key, INK), bg=LIGHT if key == category else WHITE)
        self.rows = [e for e in snap.files if category == '全部' or e.category == category]
        tree = self.tree
        selected = tree.selection()
        offset = tree.yview()[0]
        tree.delete(*tree.get_children())
        for i, e in enumerate(self.rows):
            tree.insert('', 'end', iid=str(i), values=(e.name, amount(e.size), labels[e.category], e.reason),
                        tags=(e.category, 'stripe' if i % 2 else 'plain'))
        if selected and tree.exists(selected[0]):
            tree.selection_set(selected[0])
        tree.yview_moveto(offset)
        if category == '候选':
            msg = f'仅预演   ·   {len(self.rows)} 个候选，共 {snap.size("候选"):,} 字节   ·   实际释放 0 字节'
            if not self.rows:
                msg += '   ·   仅完整校验后且无引用的分片可入选'
        else:
            msg = f'{len(self.rows)} 项   ·   双击文件查看详情和登记摘要' if self.rows else '当前分类暂无文件'
        self.note.configure(text=msg)

    def show_reason(self):
        if self.snap:
            messagebox.showinfo('任务详情', self.snap.reason, parent=self.root)

    def show_file(self, _):
        if not self.tree.selection():
            return
        entry = self.rows[int(self.tree.selection()[0])]
        text = f'{entry.name}\n{entry.size:,} 字节\n{entry.reason}'
        if entry.digest:
            text += f'\n\n登记的 SHA-256\n{entry.digest[:32]}\n{entry.digest[32:]}'
        messagebox.showinfo('文件详情', text, parent=self.root)

    def configure_target(self):
        if not self.snap:
            return
        name = simpledialog.askstring('自动检测', '输入要避让的游戏进程名（含 .exe）',
                                      initialvalue=self.snap.target, parent=self.root)
        if name is not None:
            name = name.strip()
            if valid_target(name):
                self.send('target', name)
            else:
                messagebox.showwarning('文件名无效', '请仅输入文件名，例如 Overwatch.exe。', parent=self.root)

    def preview_only(self):
        if self.snap:
            self.preview_pending = True
            self.tree.delete(*self.tree.get_children())
            self.note.configure(text='正在核验分片、产物和引用…')
            self.send('scan')

    def activate(self):
        s = self.snap
        if s is None:
            return
        if s.viewing:
            self.send('select', s.history[0])
        elif s.state == '需检查':
            self.send('retry')
        elif not s.key or s.complete:
            self.send('start')
        else:
            self.send('manual', not s.manual)

    def toggle(self, key):
        if self.snap:
            self.send(key, not getattr(self.snap, key))

    def send(self, action, value=None):
        if not self.closing and not self.failed:
            self.worker.send(action, value)

    def display(self, snap):
        if self.snap and self.snap.key != snap.key:
            self.filter = '全部'
        self.snap = snap
        warning = snap.state in ('已暂停', '等待中', '需检查')
        color = AMBER if warning else TEAL if snap.complete else BLUE
        self.badge.configure(text=snap.state, fg=color, bg='#fff1dd' if warning else '#e4f7ef' if snap.complete else LIGHT)
        self.progress.configure(text=f'{snap.done} / {COUNT} 批   ·   已写入 {amount(snap.done * SIZE)}')
        self.draw_ring(snap.done, color)
        self.reason.configure(text=snap.reason, fg=AMBER if warning else MUTE)
        if snap.viewing:
            title = '返回当前任务'
        elif snap.state == '需检查':
            title = '重新检查'
        elif snap.complete:
            title = '新建示例任务'
        elif not snap.key:
            title = '开始示例任务'
        else:
            title = '解除手动暂停' if snap.manual else '手动暂停'
        self.primary.configure(text=title, state='normal')
        if warning or len(snap.reason) > 35:
            self.details.pack(side='left', padx=self.u(8))
        else:
            self.details.pack_forget()
        for key, b in self.switches.items():
            enabled = getattr(snap, key)
            b.configure(text='已开启' if enabled else '已关闭', bg=BLUE if enabled else BG, fg=WHITE if enabled else MUTE,
                        activebackground=LIGHT, activeforeground=BLUE)
        status = {'game':'游戏中', 'clear':'未运行', 'error':'检测失败', 'off':'未检测'}[snap.signal]
        self.signal.configure(text=f'{shorten(snap.target, 18)}  ·  {status}', fg=AMBER if snap.signal in ('error','game') else MUTE)
        if snap.history:
            self.history = snap.history
            labels = [f'{"历史" if i else "当前"}任务  ·  {key[:8]}' for i,key in enumerate(snap.history)]
            self.combo.configure(values=labels, state='readonly' if len(labels)>1 and snap.complete else 'disabled')
            self.combo.current(self.history.index(snap.key))
        self.total.configure(text=f'{amount(snap.size())}  /  {snap.size():,} 字节')
        self.draw_bar()
        if self.preview_pending:
            self.preview_pending = False
            self.filter = '候选'
        self.select(self.filter)
        self.footer.configure(text=f'仅统计所选任务和共享检查点   ·   只读预演，不会删除文件      |      F5 重新核验      |      v{__version__}')

    def poll(self):
        try:
            while True:
                event = self.worker.events.get_nowait()
                if isinstance(event, str):
                    self.failed = event
                    self.badge.configure(text='已停止', fg=AMBER)
                    self.reason.configure(text=event, fg=AMBER)
                    self.progress.configure(text='请检查后重新打开')
                    for b in [self.primary, self.refresh, self.preview, self.change, *self.switches.values()]:
                        b.configure(state='disabled')
                    self.tree.delete(*self.tree.get_children())
                    self.note.configure(text='已停止预演，所有文件保持原状')
                    self.snap = None
                else:
                    self.display(event)
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(80, self.poll)

    def close(self):
        if not self.closing:
            self.closing = True
            self.worker.send('close')
            self.root.withdraw()
        if self.worker.is_alive():
            self.root.after(25, self.close)
        else:
            self.root.destroy()


def build_root():
    if os.name == 'nt':
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    root.withdraw()
    if getattr(sys, 'frozen', False):
        root.iconbitmap(str(Path(sys._MEIPASS) / 'res' / 'quietrun.ico'))
    return root


def launch(directory):
    root = build_root()
    Window(root, directory)
    root.deiconify()
    root.mainloop()


def check_ui(directory):
    """Drive only our own withdrawn widgets. Never map a window or send system input."""
    results = []
    for phase in (1, 2):
        root = build_root()
        errors = []
        root.report_callback_exception = lambda typ, value, trace: errors.append(str(value))
        app = Window(root, directory, source=lambda: [])

        def wait_for(label, condition, timeout=8):
            until = time.monotonic() + timeout
            while time.monotonic() < until:
                root.update()
                if errors or app.failed or root.state() != 'withdrawn':
                    raise AssertionError((errors, app.failed, root.state()))
                if app.snap and condition(app.snap):
                    results.append([label, app.snap.done, app.snap.state, len(app.tree.get_children())])
                    return
                time.sleep(.03)
            raise TimeoutError(label)

        try:
            wait_for('载入', lambda _: True)
            results.append(dict(scale=app.scale, requested=[root.winfo_reqwidth(), root.winfo_reqheight()],
                                minimum=list(root.minsize()), ring_width=app.ring.winfo_width(),
                                table_width=app.tree.winfo_width()))
            if phase == 1:
                app.primary.invoke()
                wait_for('生成分片', lambda s: s.done == 1)
                app.switches['simulation'].invoke()
                wait_for('模拟暂停', lambda s: s.simulation and s.state == '已暂停')
                app.tabs['保护'].invoke()
                wait_for('受保护明细', lambda s: len(app.rows) == s.done + 1)
                app.preview.invoke()
                wait_for('零候选', lambda _: len(app.rows) == 0 and '实际释放 0' in app.note['text'])
            else:
                wait_for('重开', lambda s: s.simulation and s.done == 1)
                app.primary.invoke()
                wait_for('手动暂停', lambda s: s.manual)
                app.switches['simulation'].invoke()
                wait_for('手动暂停优先', lambda s: not s.simulation and s.reason == '手动暂停')
                app.primary.invoke()
                wait_for('续跑', lambda s: s.done >= 2)
                app.refresh.invoke()
                wait_for('明细刷新', lambda s: len(app.rows) == s.done + 1)
        finally:
            app.close()
            if app.worker.is_alive():
                root.mainloop()
            app.worker.join(5)
            if app.worker.is_alive():
                raise RuntimeError('后台线程未退出')
    with (directory / 'ui-report.json').open('x', encoding='utf-8') as stream:
        json.dump(results, stream, ensure_ascii=False, indent=2)
