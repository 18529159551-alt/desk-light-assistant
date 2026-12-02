import asyncio
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import ttk

from try_jjz_direct import load_authorization, run


class LightPanel:
    def __init__(self, root, smoke_test=False):
        self.root = root
        self.smoke_test = smoke_test
        self.exit_code = 1
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = None
        root.title("桌前灯带 · 蓝牙控制")
        root.resizable(False, False)
        root.configure(bg="#fbf7ef")
        root.protocol("WM_DELETE_WINDOW", self.close)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Lamp.TFrame", background="#fbf7ef")
        style.configure("Lamp.TLabel", background="#fbf7ef", foreground="#302a23",
                        font=("Microsoft YaHei UI", 10))
        style.configure("Title.Lamp.TLabel", font=("Microsoft YaHei UI", 19, "bold"))
        style.configure("Status.Lamp.TLabel", foreground="#675d50")
        style.configure("Apply.TButton", font=("Microsoft YaHei UI", 10, "bold"), padding=(12, 6))

        panel = ttk.Frame(root, style="Lamp.TFrame", padding=24)
        panel.grid(sticky="nsew")
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text="桌前灯带", style="Title.Lamp.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))

        self.power = tk.BooleanVar(value=False)
        self.brightness = tk.DoubleVar(value=1)
        self.temperature = tk.DoubleVar(value=2700)
        self.brightness_label = tk.StringVar(value="1%")
        self.temperature_label = tk.StringVar(value="2700 K")
        self.status = tk.StringVar(value="正在读取灯带…")
        self.apply_power = ttk.Checkbutton(panel, text="开灯", variable=self.power)
        self.apply_power.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 14))
        self.brightness_scale = self.add_scale(panel, 2, "亮度", self.brightness, 1, 100,
                                               self.brightness_label, "%")
        self.temperature_scale = self.add_scale(panel, 3, "色温", self.temperature, 2700, 6500,
                                                self.temperature_label, " K")
        actions = ttk.Frame(panel, style="Lamp.TFrame")
        actions.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(16, 12))
        self.refresh = ttk.Button(actions, text="读取状态", command=lambda: self.submit())
        self.refresh.pack(side="left")
        self.apply = ttk.Button(actions, text="应用设置", command=self.apply_settings, style="Apply.TButton")
        self.apply.pack(side="right")
        ttk.Label(panel, textvariable=self.status, style="Status.Lamp.TLabel", wraplength=338).grid(
            row=5, column=0, columnspan=3, sticky="w")
        self.controls = (self.apply_power, self.brightness_scale, self.temperature_scale, self.apply)
        root.after(50, self.submit)

    def add_scale(self, panel, row, label, value, start, end, display, suffix):
        ttk.Label(panel, text=label, style="Lamp.TLabel", width=5).grid(row=row, column=0, sticky="w", pady=9)
        widget = ttk.Scale(panel, from_=start, to=end, variable=value, length=205,
                           command=lambda changed: display.set(f"{round(float(changed))}{suffix}"))
        widget.grid(row=row, column=1, sticky="ew", padx=(6, 10))
        ttk.Label(panel, textvariable=display, style="Lamp.TLabel", width=8, anchor="e").grid(
            row=row, column=2, sticky="e")
        return widget

    def apply_settings(self):
        self.submit({"brightness": round(self.brightness.get()),
                     "temperature": round(self.temperature.get()), "power": int(self.power.get())})

    def submit(self, updates=None):
        self.status.set("正在连接并与灯带同步…")
        for widget in (*self.controls, self.refresh):
            widget.state(["disabled"])
        self.future = self.executor.submit(self.read_or_write, updates)
        self.root.after(100, self.poll)

    @staticmethod
    def read_or_write(updates):
        return asyncio.run(run(load_authorization(), updates=updates))

    def poll(self):
        if not self.future.done():
            self.root.after(100, self.poll)
            return
        try:
            state = self.future.result()
        except Exception as error:
            self.status.set("未收到灯带确认。确认灯带通电后，点击「读取状态」重试。")
            if self.smoke_test:
                print(f"Panel read failed: {error}", flush=True)
        else:
            self.power.set(bool(state["power"]))
            self.brightness.set(state["brightness"])
            self.temperature.set(state["temperature"])
            self.brightness_label.set(f"{state['brightness']}%")
            self.temperature_label.set(f"{state['temperature']} K")
            self.status.set("已通过蓝牙读回当前设置")
            for widget in self.controls:
                widget.state(["!disabled"])
            self.exit_code = 0
            if self.smoke_test:
                print(f"Panel synchronized with device: {state}", flush=True)
        self.refresh.state(["!disabled"])
        self.future = None
        if self.smoke_test:
            self.close()

    def close(self):
        if self.future and not self.future.done():
            self.status.set("正在等待灯带返回结果…")
            return
        self.executor.shutdown(wait=False)
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    smoke_test = "--smoke-test" in sys.argv
    if smoke_test:
        window.withdraw()
    panel = LightPanel(window, smoke_test=smoke_test)
    window.mainloop()
    sys.exit(panel.exit_code if smoke_test else 0)
