import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from preset_utils import (
    DEFAULT_VST3_DIR,
    get_presets_dir,
    list_preset_files,
    list_vst3_plugins,
)


class PresetCaptureApp:
    def __init__(self, root):
        self.root = root
        self.root.title("ComfyUI VST3 Preset Capturer")
        self.root.geometry("540x430")
        self.root.resizable(False, False)

        self.all_plugins = [p for p in list_vst3_plugins() if p != "None"]
        self.custom_vst_path = ""

        pad = {"padx": 12, "pady": 4}

        # Search filter
        ttk.Label(root, text="1. Select VST3 Instrument or Effect (filter below):").pack(anchor="w", **pad)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", self._filter_plugins)
        ttk.Entry(root, textvariable=self.search_var).pack(fill="x", padx=12)

        # Plugin listbox
        list_frame = ttk.Frame(root)
        list_frame.pack(fill="both", expand=True, padx=12, pady=6)
        self.listbox = tk.Listbox(list_frame, height=10, exportselection=False)
        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scrollbar.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._populate_list(self.all_plugins)

        # Browse fallback
        browse_row = ttk.Frame(root)
        browse_row.pack(fill="x", padx=12)
        ttk.Button(browse_row, text="Browse other .vst3...", command=self._browse_vst).pack(side="left")
        self.custom_label = ttk.Label(browse_row, text="", foreground="gray")
        self.custom_label.pack(side="left", padx=8)

        # Output preset name
        ttk.Label(root, text="2. New Preset Name (saved to ComfyUI\\presets\\):").pack(anchor="w", **pad)
        self.name_var = tk.StringVar()
        ttk.Entry(root, textvariable=self.name_var).pack(fill="x", padx=12)

        # Optional starting preset
        ttk.Label(root, text="3. Optional: Load Existing .bin Preset to Tweak:").pack(anchor="w", **pad)
        self.load_var = tk.StringVar(value="None")
        self.load_combo = ttk.Combobox(
            root, textvariable=self.load_var, values=list_preset_files(), state="readonly"
        )
        self.load_combo.pack(fill="x", padx=12)

        # Launch button + status
        self.launch_btn = ttk.Button(root, text="Open VST & Capture Preset", command=self._launch_capture)
        self.launch_btn.pack(pady=12)

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(root, textvariable=self.status_var, foreground="gray").pack(anchor="w", padx=12)

    def _populate_list(self, items):
        self.listbox.delete(0, tk.END)
        for item in items:
            self.listbox.insert(tk.END, item)

    def _filter_plugins(self, *_):
        query = self.search_var.get().strip().lower()
        filtered = [p for p in self.all_plugins if query in p.lower()]
        self._populate_list(filtered)

    def _browse_vst(self):
        path = filedialog.askopenfilename(
            title="Select a .vst3 file",
            initialdir=DEFAULT_VST3_DIR,
            filetypes=[("VST3 Plugins", "*.vst3"), ("All Files", "*.*")],
        )
        if path:
            self.custom_vst_path = path
            self.listbox.selection_clear(0, tk.END)
            self.custom_label.config(text=os.path.basename(path))

    def _get_selected_vst(self):
        sel = self.listbox.curselection()
        if sel:
            rel = self.listbox.get(sel[0])
            return os.path.join(DEFAULT_VST3_DIR, rel)
        if self.custom_vst_path:
            return self.custom_vst_path
        return None

    def _launch_capture(self):
        vst_path = self._get_selected_vst()
        if not vst_path:
            messagebox.showwarning("No Plugin Selected", "Select a VST3 plugin from the list first.")
            return

        preset_name = self.name_var.get().strip()
        if not preset_name:
            messagebox.showwarning("No Preset Name", "Enter a filename for the new preset (e.g. moog_bass_01).")
            return

        capture_script = os.path.join(SCRIPT_DIR, "capture_preset.py")
        cmd = [sys.executable, capture_script, vst_path, preset_name]

        existing = self.load_var.get()
        if existing and existing != "None":
            cmd.extend(["--load", os.path.join(get_presets_dir(), existing)])

        self.status_var.set(f"Opening {os.path.basename(vst_path)}... Close the VST window to save.")
        self.launch_btn.config(state="disabled")
        self.root.update_idletasks()

        flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        result = subprocess.run(cmd, creationflags=flags)

        self.launch_btn.config(state="normal")
        if result.returncode == 0:
            self.load_combo["values"] = list_preset_files()
            self.status_var.set(f"Saved: {preset_name}")
            messagebox.showinfo("Preset Saved", f"Saved {preset_name} to ComfyUI\\presets\\")
        else:
            self.status_var.set("Capture failed.")
            messagebox.showerror("Capture Error", f"Capture exited with code {result.returncode}.")


if __name__ == "__main__":
    root = tk.Tk()
    PresetCaptureApp(root)
    root.mainloop()