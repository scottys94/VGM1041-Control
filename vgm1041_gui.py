import io
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, scrolledtext, ttk
import urllib.request
import webbrowser
import serial
import serial.tools.list_ports

TARGET_VID = 0x0403
TARGET_PID = 0x6015


def resource_path(relative_path):
  """Get absolute path to resource, works for dev and for PyInstaller."""
  try:
    # PyInstaller creates a temp folder and stores path in _MEIPASS
    base_path = sys._MEIPASS
  except AttributeError:
    base_path = os.path.abspath(".")
  return os.path.join(base_path, relative_path)


def is_target_mixer_port(port_info):
  """Return True if the port matches the FT231X VID/PID for the VGM1041 bridge."""
  if port_info.vid == TARGET_VID and port_info.pid == TARGET_PID:
    return True
  hwid = (port_info.hwid or "").upper()
  return "VID_0403&PID_6015" in hwid or "0403:6015" in hwid


class VGM1041RemoteApp:

  def __init__(self, root):
    self.root = root
    self.root.title("ACI VGM1041 Control - v1.0")
    self.root.geometry("980x910")

    # Set custom window icon (.ico) using app_icon.ico
    try:
      icon_path = resource_path("app_icon.ico")
      self.root.iconbitmap(icon_path)
    except Exception:
      pass

    # Terminal styling state & live capture state
    self.term_font_size = 10
    self.term_fg_color = "#00ff00"
    self.is_capturing = False
    self.log_file = None

    self.ser = None
    self.is_connected = False
    self.serial_queue = queue.Queue()

    # Main Menu Bar (Help & Manual)
    self.setup_menu()

    # Main Layout
    self.setup_ui()

    # Start queue processor for terminal updates
    self.root.after(100, self.process_serial_queue)

    # Automatically attempt connection on startup, then wake
    self.root.after(300, self.auto_connect_and_wake)

  def setup_menu(self):
    menubar = tk.Menu(self.root)

    # Help Menu
    help_menu = tk.Menu(menubar, tearoff=0)
    help_menu.add_command(
        label="Mixer User Manual (PDF)",
        command=lambda: webbrowser.open(
            "https://aci-applicad.com/wp-content/uploads/2023/06/VGM_1041_ver_204.pdf"
        ),
    )
    help_menu.add_separator()
    help_menu.add_command(
        label="About ACI VGM1041 Control",
        command=lambda: messagebox.showinfo(
            "About",
            "ACI VGM1041 Remote Control Utility\nVersion 1.0\nDesigned for"
            " version 3.00h firmware.",
        ),
    )
    menubar.add_cascade(label="Help", menu=help_menu)

    self.root.config(menu=menubar)

  def setup_ui(self):
    # --- Top: Connection & Status Frame ---
    conn_frame = ttk.LabelFrame(
        self.root, text="Serial Connection", padding=10
    )
    conn_frame.pack(fill="x", padx=10, pady=8)

    self.status_var = tk.StringVar(value="Not Connected")
    lbl_status = ttk.Label(
        conn_frame,
        textvariable=self.status_var,
        font=("Arial", 10, "bold"),
        foreground="blue",
    )
    lbl_status.pack(side="left", padx=5)

    ttk.Label(conn_frame, text="Port:").pack(side="left", padx=(20, 2))
    self.port_cb = ttk.Combobox(conn_frame, width=12, state="readonly")
    self.port_cb.pack(side="left", padx=2)
    self.refresh_port_list()

    btn_connect = ttk.Button(
        conn_frame, text="Connect", command=self.manual_connect
    )
    btn_connect.pack(side="left", padx=5)

    btn_disconnect = ttk.Button(
        conn_frame, text="Disconnect", command=self.disconnect_serial
    )
    btn_disconnect.pack(side="left", padx=5)

    btn_rescan = ttk.Button(
        conn_frame, text="Re-Scan Ports", command=self.refresh_port_list
    )
    btn_rescan.pack(side="right", padx=5)

    # --- Top Panel: Actions & Pages ---
    action_frame = ttk.LabelFrame(self.root, text="Actions & Pages", padding=10)
    action_frame.pack(fill="x", padx=10, pady=5)

    action_container = ttk.Frame(action_frame)
    action_container.pack(anchor="center")

    left_actions_frame = ttk.Frame(action_container)
    left_actions_frame.pack(side="left", padx=(0, 10))

    # Row 1: Actions (Centered)
    row1_frame = ttk.Frame(left_actions_frame)
    row1_frame.pack(pady=(0, 6), anchor="center")

    ttk.Label(
        row1_frame, text="Actions:", font=("Arial", 9, "bold")
    ).pack(side="left", padx=(0, 6))

    btn_refresh = ttk.Button(
        row1_frame, text="Refresh", command=lambda: self.send_key(b" ")
    )
    btn_refresh.pack(side="left", padx=3)

    btn_eq = ttk.Button(
        row1_frame, text="Auto EQ", command=lambda: self.send_command("eq")
    )
    btn_eq.pack(side="left", padx=3)

    btn_bypass = ttk.Button(
        row1_frame, text="Bypass Filters", command=lambda: self.send_key(b"b")
    )
    btn_bypass.pack(side="left", padx=3)

    btn_pink = ttk.Button(
        row1_frame, text="Pink Noise", command=lambda: self.send_key(b"k")
    )
    btn_pink.pack(side="left", padx=3)

    btn_boost = ttk.Button(
        row1_frame, text="Boost Outputs", command=lambda: self.send_key(b"t")
    )
    btn_boost.pack(side="left", padx=3)

    # Row 2: Pages (Centered)
    row2_frame = ttk.Frame(left_actions_frame)
    row2_frame.pack(pady=(2, 0), anchor="center")

    ttk.Label(row2_frame, text="Pages:", font=("Arial", 9, "bold")).pack(
        side="left", padx=(0, 6)
    )

    btn_screen_mics = ttk.Button(
        row2_frame, text="Mic Options", command=lambda: self.send_key(b"m")
    )
    btn_screen_mics.pack(side="left", padx=3)

    btn_screen_filters = ttk.Button(
        row2_frame, text="Filters", command=lambda: self.send_key(b"f")
    )
    btn_screen_filters.pack(side="left", padx=3)

    btn_screen_graph = ttk.Button(
        row2_frame, text="Graph Response", command=lambda: self.send_key(b"g")
    )
    btn_screen_graph.pack(side="left", padx=3)

    # Right Side: Save Config Button
    btn_save = tk.Button(
        action_container,
        text="Save\nConfig",
        font=("Arial", 9, "bold"),
        bg="#e0e0e0",
        relief="raised",
        width=9,
        height=3,
        command=lambda: self.send_key(b"s"),
    )
    btn_save.pack(side="left", padx=(5, 0))

    # --- Mixer Remote Controls ---
    control_frame = ttk.LabelFrame(
        self.root, text="Mixer Remote Controls", padding=12
    )
    control_frame.pack(fill="x", padx=10, pady=5)

    pad_inner = ttk.Frame(control_frame)
    pad_inner.pack(anchor="center")

    nav_frame = ttk.Frame(pad_inner)
    nav_frame.grid(row=0, column=0, padx=25)
    ttk.Label(
        nav_frame, text="Navigation", font=("Arial", 9, "bold")
    ).pack(pady=(0, 2))

    nav_cluster = ttk.Frame(nav_frame)
    nav_cluster.pack(pady=2)

    btn_up = ttk.Button(
        nav_cluster,
        text="▲ Up",
        width=10,
        command=lambda: self.send_key(b"p"),
    )
    btn_up.grid(row=0, column=1, pady=2)

    lower_arrows = ttk.Frame(nav_cluster)
    lower_arrows.grid(row=1, column=0, columnspan=3, pady=2)

    btn_left = ttk.Button(
        lower_arrows,
        text="◀ Left",
        width=9,
        command=lambda: self.send_key(b"l"),
    )
    btn_left.pack(side="left", padx=1)

    btn_down = ttk.Button(
        lower_arrows,
        text="▼ Down",
        width=9,
        command=lambda: self.send_key(b"n"),
    )
    btn_down.pack(side="left", padx=1)

    btn_right = ttk.Button(
        lower_arrows,
        text="Right ▶",
        width=9,
        command=lambda: self.send_key(b"r"),
    )
    btn_right.pack(side="left", padx=1)

    val_frame = ttk.Frame(pad_inner)
    val_frame.grid(row=0, column=1, padx=25)
    ttk.Label(
        val_frame, text="Value Adjust", font=("Arial", 9, "bold")
    ).pack(pady=(0, 2))

    val_btns = ttk.Frame(val_frame)
    val_btns.pack(pady=2)

    ttk.Button(
        val_btns,
        text="➕ Value Up",
        width=16,
        command=lambda: self.send_key(b"u"),
    ).pack(pady=2)
    ttk.Button(
        val_btns,
        text="➖ Value Down",
        width=16,
        command=lambda: self.send_key(b"d"),
    ).pack(pady=2)

    # --- Bottom: Expanded Real-Time Serial Console ---
    terminal_frame = ttk.LabelFrame(
        self.root, text="Real-Time Serial Console", padding=10
    )
    terminal_frame.pack(fill="both", expand=True, padx=10, pady=8)

    term_toolbar = ttk.Frame(terminal_frame)
    term_toolbar.pack(fill="x", pady=(0, 5))

    self.btn_capture = tk.Button(
        term_toolbar,
        text="💾 Live Capture",
        font=("Arial", 9, "bold"),
        bg="#e0e0e0",
        relief="raised",
        command=self.toggle_capture,
    )
    self.btn_capture.pack(side="left", padx=2)

    btn_term_settings = ttk.Button(
        term_toolbar, text="⚙ Terminal Settings", command=self.open_terminal_settings
    )
    btn_term_settings.pack(side="left", padx=5)

    self.term_text = scrolledtext.ScrolledText(
        terminal_frame,
        wrap="word",
        bg="#1e1e1e",
        fg=self.term_fg_color,
        font=("Consolas", self.term_font_size),
    )
    self.term_text.pack(fill="both", expand=True, padx=5, pady=5)

    cmd_frame = ttk.Frame(self.root, padding=5)
    cmd_frame.pack(fill="x", padx=10, pady=(0, 10))

    ttk.Label(cmd_frame, text="Send Custom:").pack(side="left", padx=5)
    self.cmd_entry = ttk.Entry(cmd_frame, font=("Consolas", 11))
    self.cmd_entry.pack(side="left", fill="x", expand=True, padx=5)
    self.cmd_entry.bind("<Return>", self.send_manual_command)

    btn_send = ttk.Button(
        cmd_frame, text="Send", command=self.send_manual_command
    )
    btn_send.pack(side="right", padx=5)

  def write_live_log(self, text):
    """Writes text directly to the open log file in real-time."""
    if self.is_capturing and self.log_file:
      try:
        self.log_file.write(text)
        self.log_file.flush()
      except Exception:
        pass

  def toggle_capture(self):
    """Toggles live file capture on/off."""
    if not self.is_capturing:
      file_path = filedialog.asksaveasfilename(
          defaultextension=".txt",
          filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
          title="Save Live Console Log As",
          initialfile=f"vgm1041_live_log_{int(time.time())}.txt",
      )
      if not file_path:
        return

      try:
        self.log_file = open(file_path, "w", encoding="utf-8")
        self.is_capturing = True
        self.btn_capture.config(
            text="⏹ Stop Live Capture",
            bg="#28a745",
            fg="white",
            relief="sunken",
        )
        self.write_live_log(
            f"--- Live Capture Started: {time.ctime()} ---\n\n"
        )
      except Exception as e:
        messagebox.showerror("Error", f"Could not open log file for writing:\n{e}")
    else:
      self.is_capturing = False
      if self.log_file:
        try:
          self.write_live_log(f"\n\n--- Live Capture Stopped: {time.ctime()} ---")
          self.log_file.close()
        except Exception:
          pass
        self.log_file = None

      self.btn_capture.config(
          text="💾 Live Capture", bg="#e0e0e0", fg="black", relief="raised"
      )
      messagebox.showinfo(
          "Capture Saved",
          "Live console capture stopped and saved successfully.",
      )

  def open_terminal_settings(self):
    settings_win = tk.Toplevel(self.root)
    settings_win.title("Terminal Settings")
    settings_win.geometry("320x200")
    settings_win.resizable(False, False)
    settings_win.grab_set()

    f_frame = ttk.Frame(settings_win, padding=15)
    f_frame.pack(fill="x")
    ttk.Label(f_frame, text="Font Size:", font=("Arial", 10, "bold")).pack(
        side="left"
    )

    size_var = tk.IntVar(value=self.term_font_size)
    size_spin = ttk.Spinbox(
        f_frame, from_=8, to=24, textvariable=size_var, width=6, state="readonly"
    )
    size_spin.pack(side="right")

    c_frame = ttk.Frame(settings_win, padding=15)
    c_frame.pack(fill="x")
    ttk.Label(c_frame, text="Text Color:", font=("Arial", 10, "bold")).pack(
        side="left"
    )

    color_btn = tk.Button(
        c_frame,
        text="Choose Color",
        bg=self.term_fg_color,
        width=12,
        command=lambda: pick_color(),
    )
    color_btn.pack(side="right")

    current_color = [self.term_fg_color]

    def pick_color():
      chosen = colorchooser.askcolor(
          initialcolor=current_color[0], title="Choose Terminal Text Color"
      )
      if chosen[1]:
        current_color[0] = chosen[1]
        color_btn.config(bg=chosen[1])

    def apply_settings():
      self.term_font_size = size_var.get()
      self.term_fg_color = current_color[0]
      self.term_text.config(
          font=("Consolas", self.term_font_size), fg=self.term_fg_color
      )
      settings_win.destroy()

    btn_apply = ttk.Button(
        settings_win, text="Apply Settings", command=apply_settings
    )
    btn_apply.pack(pady=10)

  def refresh_port_list(self):
    port_infos = list(serial.tools.list_ports.comports())
    ports = [port.device for port in port_infos]
    self.port_cb["values"] = ports

    matched = [port.device for port in port_infos if is_target_mixer_port(port)]
    if matched:
      self.port_cb.set(matched[0])
    elif ports:
      self.port_cb.set(ports[0])

  def auto_connect_and_wake(self):
    port_infos = list(serial.tools.list_ports.comports())
    matched = [port.device for port in port_infos if is_target_mixer_port(port)]
    if matched:
      self.port_cb.set(matched[0])
      self.manual_connect()
      self.root.after(500, lambda: self.send_key(b" "))
    elif port_infos:
      self.port_cb.set(port_infos[0].device)
      self.term_text.insert(
          tk.END,
          "\n--- No VID 0403 / PID 6015 COM port detected automatically."
          " Selected first available port; click Connect if needed. ---\n",
      )
    else:
      self.term_text.insert(
          tk.END,
          "\n--- No COM ports found automatically. Please connect mixer and"
          " click Connect. ---\n",
      )

  def manual_connect(self):
    selected_port = self.port_cb.get()
    if not selected_port:
      messagebox.showerror("Error", "Please select a COM port first!")
      return

    if self.ser and self.ser.is_open:
      self.ser.close()

    try:
      self.ser = serial.Serial(selected_port, baudrate=115200, timeout=1.0)
      time.sleep(0.5)
      self.is_connected = True
      self.status_var.set(f"Connected to {selected_port}")
      threading.Thread(target=self.read_serial_loop, daemon=True).start()
      self.term_text.insert(
          tk.END, f"\n--- Successfully connected to {selected_port} ---\n"
      )
    except Exception as e:
      messagebox.showerror("Connection Error", str(e))

  def disconnect_serial(self):
    if self.ser and self.ser.is_open:
      self.is_connected = False
      self.ser.close()
      self.status_var.set("Not Connected")
      self.term_text.insert(tk.END, "\n--- Disconnected ---\n")

  def read_serial_loop(self):
    while self.is_connected and self.ser and self.ser.is_open:
      try:
        if self.ser.in_waiting > 0:
          data = self.ser.read(self.ser.in_waiting).decode(
              "ascii", errors="ignore"
          )
          self.serial_queue.put(data)
        else:
          time.sleep(0.03)
      except Exception:
        break

  def process_serial_queue(self):
    while not self.serial_queue.empty():
      text = self.serial_queue.get()
      self.term_text.insert(tk.END, text)
      self.write_live_log(text)
      self.term_text.see(tk.END)
    self.root.after(100, self.process_serial_queue)

  def send_key(self, byte_val):
    if self.ser and self.ser.is_open:
      self.ser.write(byte_val)
      char_repr = (
          "Refresh/Space"
          if byte_val == b" "
          else byte_val.decode("ascii", "ignore")
      )
      log_str = f"\n[Sent Key: {char_repr}]\n"
      self.term_text.insert(tk.END, log_str)
      self.write_live_log(log_str)
      self.term_text.see(tk.END)
    else:
      messagebox.showwarning("Not Connected", "Please connect to a COM port first!")

  def send_command(self, cmd_str):
    if self.ser and self.ser.is_open:
      self.ser.write(cmd_str.encode("ascii"))
      log_str = f"\n[Sent Command: {cmd_str}]\n"
      self.term_text.insert(tk.END, log_str)
      self.write_live_log(log_str)
      self.term_text.see(tk.END)
    else:
      messagebox.showwarning("Not Connected", "Please connect to a COM port first!")

  def send_manual_command(self, event=None):
    cmd = self.cmd_entry.get()
    if self.ser and self.ser.is_open and cmd:
      self.ser.write(cmd.encode("ascii"))
      log_str = f"\n[Sent Custom: {cmd}]\n"
      self.term_text.insert(tk.END, log_str)
      self.write_live_log(log_str)
      self.term_text.see(tk.END)
      self.cmd_entry.delete(0, tk.END)


if __name__ == "__main__":
  try:
    root = tk.Tk()
    app = VGM1041RemoteApp(root)
    root.mainloop()
  except Exception as e:
    root_err = tk.Tk()
    root_err.withdraw()
    messagebox.showerror("Fatal Error", f"Application failed to start:\n{e}")
