#!/usr/bin/env python3
"""
potentiostat_gui_full_fixed.py

Full-feature Tkinter GUI for Arduino-based potentiostat (fixed CSV save blocking).
Features:
 - Connect / Disconnect (auto port detection, editable)
 - Send parameters (SCAN_RATE, POT_LOW, POT_HIGH, PULSES, RESISTOR)
 - Start / Stop waveform
 - Live Matplotlib I-V plot embedded in Tkinter
 - Console log panel (connection/status/messages)
 - Save CSV data to ./data/CSV/ (threaded, non-blocking)
 - Save PNG plot to ./data/PNG/ (threaded, non-blocking) with timestamp overlay
 - Cycle detection, per-cycle stats and averaged stats
"""

import os
import time
import csv
import threading
import queue
from datetime import datetime
import serial
import serial.tools.list_ports
import tkinter as tk
from tkinter import ttk, messagebox
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.animation import FuncAnimation
import numpy as np

# -------------------------
# CONFIG / GLOBALS
# -------------------------
BAUDRATE = 9600
SERIAL_TIMEOUT = 1.0
MOVING_AVG_WINDOW = 5

ser = None
serial_queue = queue.Queue()
log_queue = queue.Queue()
data_lock = threading.Lock()
data = []               # list of (voltage, current)
all_cycles_data = []
cycle_stats = []
is_running = False

RESISTOR_GAINS = {
    "Gain1 (330Ω)": 330,
    "Gain2 (1.5kΩ)": 1500,
    "Gain3 (2kΩ)": 2000,
    "Gain4 (10kΩ)": 10000,
    "Gain5 (100kΩ)": 100000
}

VOLTAGE_SWEEP_RANGES = {
    "-0.5V to +0.5V": {"potential_low": 0, "potential_high": 1},
    "-1V to +1V": {"potential_low": 0, "potential_high": 2},
    "-1.5V to +1.5V": {"potential_low": 0, "potential_high": 3},
    "-2V to +2V": {"potential_low": 0, "potential_high": 4},
    "-2.5V to +2.5V": {"potential_low": 0, "potential_high": 5}
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data", "CSV")
PLOTS_DIR = os.path.join(BASE_DIR, "data", "PNG")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PLOTS_DIR, exist_ok=True)

# -------------------------
# Helpers
# -------------------------
def log_console(text):
    log_queue.put(text)

def find_serial_port_auto():
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        return None
    for p in ports:
        desc = (p.description or "").lower()
        if any(k in desc for k in ("arduino", "usb serial", "ch340", "cp210")):
            return p.device
    return ports[0].device

def safe_write_serial(s, txt):
    try:
        s.write((txt + "\n").encode())
    except Exception as e:
        log_console(f"[ERROR] Serial write failed: {e}")

# -------------------------
# Serial reader thread
# -------------------------
def serial_reader_thread(port_device, stop_event):
    global ser
    try:
        ser = serial.Serial(port_device, BAUDRATE, timeout=SERIAL_TIMEOUT)
        time.sleep(2.0)  # allow Arduino reset
        greeting = ""
        try:
            greeting = ser.readline().decode(errors="ignore").strip()
        except Exception:
            greeting = ""
        if greeting:
            serial_queue.put(("MSG", f"[Arduino] {greeting}"))
            log_console(f"[Arduino] {greeting}")
        else:
            serial_queue.put(("MSG", f"[Connected] {port_device}"))
            log_console(f"[Connected] {port_device}")
    except Exception as e:
        serial_queue.put(("MSG", f"[ERROR] Failed to open {port_device}: {e}"))
        log_console(f"[ERROR] Failed to open {port_device}: {e}")
        return

    while not stop_event.is_set():
        try:
            line = ser.readline().decode(errors="ignore").strip()
            if not line:
                continue
            if line.startswith("DATA"):
                parts = line.split(",")
                if len(parts) >= 3:
                    try:
                        v = float(parts[1])
                        i = float(parts[2])
                        serial_queue.put(("DATA", v, i))
                    except ValueError:
                        serial_queue.put(("MSG", f"[WARN] Bad DATA: {line}"))
                else:
                    serial_queue.put(("MSG", f"[WARN] Malformed DATA line: {line}"))
            else:
                serial_queue.put(("MSG", line))
        except Exception as e:
            serial_queue.put(("MSG", f"[ERROR] Serial read error: {e}"))
            break

    try:
        if ser and ser.is_open:
            ser.close()
    except Exception:
        pass
    serial_queue.put(("MSG", "[Serial thread stopped]"))

# -------------------------
# Data processing (cycle)
# -------------------------
def process_cycle_data(cycle_data):
    global cycle_stats
    if not cycle_data:
        return
    voltages, currents = zip(*cycle_data)
    currents_np = np.array(currents)
    max_current = np.max(currents_np)
    min_current = np.min(currents_np)
    max_idx = int(np.argmax(currents_np))
    min_idx = int(np.argmin(currents_np))
    voltage_at_max = voltages[max_idx]
    voltage_at_min = voltages[min_idx]
    ratio = max_current / min_current if min_current != 0 else float('inf')

    entry = {
        'max_current': float(max_current),
        'min_current': float(min_current),
        'voltage_at_max_current': float(voltage_at_max),
        'voltage_at_min_current': float(voltage_at_min),
        'ratio': float(ratio)
    }
    cycle_stats.append(entry)
    log_console(f"[Cycle {len(cycle_stats)}] Max I={max_current:.6e} A at {voltage_at_max:.4f} V, Min I={min_current:.6e} A at {voltage_at_min:.4f} V")

# -------------------------
# Utility: moving average
# -------------------------
def moving_average(arr, window):
    if len(arr) < window:
        return arr
    smoothed = []
    for i in range(len(arr)):
        if i < window - 1:
            smoothed.append(arr[i])
        else:
            window_slice = arr[i - window + 1: i + 1]
            avg_v = sum(x[0] for x in window_slice) / window
            avg_i = sum(x[1] for x in window_slice) / window
            smoothed.append((avg_v, avg_i))
    return smoothed

# -------------------------
# GUI class
# -------------------------
class PotentiostatGUI:
    def __init__(self, root):
        self.root = root
        root.title("Arduino Electrochemical Interface (Raspberry Pi compatible)")
        root.geometry("1400x900")

        self.stop_event = threading.Event()
        self.serial_thread = None

        self.main_container = ttk.Frame(root, padding="12")
        self.main_container.pack(fill=tk.BOTH, expand=True)

        self.left_panel = ttk.LabelFrame(self.main_container, text="Control Panel", padding="12")
        self.left_panel.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))

        self.right_panel = ttk.LabelFrame(self.main_container, text="Real-time Plot", padding="12")
        self.right_panel.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # connection status
        conn_frame = ttk.Frame(self.left_panel)
        conn_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(conn_frame, text="Connection Status:", font=('Arial', 11, 'bold')).pack(anchor=tk.W)
        self.connection_status = ttk.Label(conn_frame, text="Disconnected", foreground="red", font=('Arial', 10, 'bold'))
        self.connection_status.pack(anchor=tk.W, pady=(5,0))

        # input frame
        input_frame = ttk.Frame(self.left_panel)
        input_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(input_frame, text="COM / Port:").grid(row=0, column=0, sticky=tk.W, pady=5)
        suggested_port = find_serial_port_auto()
        self.com_port_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
        self.com_port_entry.grid(row=0, column=1, sticky=tk.W, padx=(10, 0), pady=5)
        if suggested_port:
            self.com_port_entry.insert(0, suggested_port)
        else:
            self.com_port_entry.insert(0, "")

        ttk.Label(input_frame, text="Scan Rate (mV/s):").grid(row=1, column=0, sticky=tk.W, pady=5)
        self.scan_rate_entry = ttk.Entry(input_frame, width=20)
        self.scan_rate_entry.grid(row=1, column=1, padx=(10,0), pady=5)
        self.scan_rate_entry.insert(0, "100")

        ttk.Label(input_frame, text="Voltage Sweep Range:").grid(row=2, column=0, sticky=tk.W, pady=5)
        self.voltage_sweep_combobox = ttk.Combobox(input_frame, values=list(VOLTAGE_SWEEP_RANGES.keys()), width=18, state="readonly")
        self.voltage_sweep_combobox.grid(row=2, column=1, padx=(10,0), pady=5)
        self.voltage_sweep_combobox.set("-0.5V to +0.5V")

        ttk.Label(input_frame, text="Number of Pulses:").grid(row=3, column=0, sticky=tk.W, pady=5)
        self.num_pulses_entry = ttk.Entry(input_frame, width=20)
        self.num_pulses_entry.grid(row=3, column=1, padx=(10,0), pady=5)
        self.num_pulses_entry.insert(0, "5")

        ttk.Label(input_frame, text="Resistor Gain:").grid(row=4, column=0, sticky=tk.W, pady=5)
        self.resistor_value_combobox = ttk.Combobox(input_frame, values=list(RESISTOR_GAINS.keys()), width=18, state="readonly")
        self.resistor_value_combobox.grid(row=4, column=1, padx=(10,0), pady=5)
        self.resistor_value_combobox.set("Gain1 (330Ω)")

        # buttons
        button_frame = ttk.Frame(self.left_panel)
        button_frame.pack(fill=tk.X, pady=(8,0))

        ttk.Button(button_frame, text="Connect", command=self.connect_pressed).pack(fill=tk.X, pady=2)
        ttk.Button(button_frame, text="Disconnect", command=self.disconnect_pressed).pack(fill=tk.X, pady=2)
        ttk.Button(button_frame, text="Send Parameters", command=self.send_parameters).pack(fill=tk.X, pady=2)
        ttk.Button(button_frame, text="Start Waveform", command=self.start_waveform).pack(fill=tk.X, pady=2)
        ttk.Button(button_frame, text="Stop Waveform", command=self.stop_waveform).pack(fill=tk.X, pady=2)
        ttk.Button(button_frame, text="Save Plot", command=self.save_plot).pack(fill=tk.X, pady=2)
        ttk.Button(button_frame, text="Reset Data", command=self.reset_plot_data).pack(fill=tk.X, pady=2)
        # keep a reference to the save button so we can disable it during save
        self.save_csv_button = ttk.Button(button_frame, text="Save Data to CSV", command=self.save_data_to_csv)
        self.save_csv_button.pack(fill=tk.X, pady=2)

        self.status_label = ttk.Label(self.left_panel, text="Ready - Connect to Arduino to begin", font=('Arial',9), foreground="blue")
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(12,0))

        # console
        console_frame = ttk.LabelFrame(self.left_panel, text="Console / Log", padding="6")
        console_frame.pack(fill=tk.BOTH, expand=False, pady=(10,0))
        self.console_text = tk.Text(console_frame, height=12, width=40, wrap='word')
        self.console_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        console_scroll = ttk.Scrollbar(console_frame, orient="vertical", command=self.console_text.yview)
        console_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.console_text['yscrollcommand'] = console_scroll.set
        self.console_text.configure(state=tk.DISABLED)

        # plot side
        self.fig, self.ax = plt.subplots(figsize=(10,8))
        self.ax.set_xlabel('Measured Voltage (V)', fontsize=12)
        self.ax.set_ylabel('Current (A)', fontsize=12)
        self.ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
        self.ax.grid(True, alpha=0.3)
        self.line_plot, = self.ax.plot([], [], 'b-', linewidth=2, label='Current vs Measured Voltage')
        self.ax.legend()

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.right_panel)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.pack(fill=tk.BOTH, expand=True)

        self.toolbar = NavigationToolbar2Tk(self.canvas, self.right_panel)
        self.toolbar.update()
        self.canvas._tkcanvas.pack(fill=tk.BOTH, expand=True)

        # animation and queue processing
        self.ani = FuncAnimation(self.fig, self.update_plot, interval=800, cache_frame_data=False)
        self.root.after(200, self.process_queues)

        self.append_console("Application started. Auto-detected port: {}".format(suggested_port or "None"))

    # console append
    def append_console(self, text):
        self.console_text.configure(state=tk.NORMAL)
        self.console_text.insert(tk.END, f"{datetime.now().strftime('%H:%M:%S')} - {text}\n")
        self.console_text.see(tk.END)
        self.console_text.configure(state=tk.DISABLED)

    # connect
    def connect_pressed(self):
        global ser
        if ser and getattr(ser, "is_open", False):
            messagebox.showinfo("Info", "Already connected.")
            return
        port = self.com_port_entry.get().strip()
        if not port:
            port = find_serial_port_auto()
            if not port:
                messagebox.showerror("Error", "No serial port provided and auto-detect failed.")
                return
            self.com_port_entry.delete(0, tk.END)
            self.com_port_entry.insert(0, port)
        self.stop_event.clear()
        self.serial_thread = threading.Thread(target=serial_reader_thread, args=(port, self.stop_event), daemon=True)
        self.serial_thread.start()
        self.connection_status.config(text=f"Connected: {port}", foreground="green")
        self.append_console(f"Connecting to {port} ...")

    # disconnect
    def disconnect_pressed(self):
        global ser
        if ser and getattr(ser, "is_open", False):
            try:
                self.stop_event.set()
                time.sleep(0.2)
                ser.close()
            except Exception:
                pass
        ser = None
        self.connection_status.config(text="Disconnected", foreground="red")
        self.append_console("Disconnected from Arduino.")

    # send parameters
    def send_parameters(self):
        global ser
        if ser is None or not getattr(ser, "is_open", False):
            messagebox.showwarning("Warning", "Please connect to Arduino first.")
            return
        try:
            scan_rate = self.scan_rate_entry.get().strip()
            num_pulses = self.num_pulses_entry.get().strip()
            selected_sweep_range_str = self.voltage_sweep_combobox.get()
            sweep_values = VOLTAGE_SWEEP_RANGES.get(selected_sweep_range_str)
            if sweep_values is None:
                messagebox.showerror("Error", "Please select a valid Voltage Sweep Range.")
                return
            potential_low = sweep_values["potential_low"]
            potential_high = sweep_values["potential_high"]
            selected_gain_str = self.resistor_value_combobox.get()
            resistor_value = RESISTOR_GAINS.get(selected_gain_str)
            if resistor_value is None:
                messagebox.showerror("Error", "Please select a valid Resistor Gain.")
                return
            commands = [
                f"SET SCAN_RATE {scan_rate}",
                f"SET POT_LOW {potential_low}",
                f"SET POT_HIGH {potential_high}",
                f"SET PULSES {num_pulses}",
                f"SET RESISTOR {resistor_value}"
            ]
            for cmd in commands:
                safe_write_serial(ser, cmd)
                time.sleep(0.12)
            self.append_console("Parameters sent to Arduino.")
        except Exception as e:
            messagebox.showerror("Error", str(e))

    # start waveform
    def start_waveform(self):
        global is_running
        if ser is None or not getattr(ser, "is_open", False):
            messagebox.showwarning("Warning", "Please connect to Arduino first.")
            return
        with data_lock:
            data.clear()
            all_cycles_data.clear()
            cycle_stats.clear()
        is_running = True
        safe_write_serial(ser, "START")
        self.append_console("START command sent. Waveform generation beginning.")

    # stop waveform
    def stop_waveform(self):
        global is_running
        if ser is None or not getattr(ser, "is_open", False):
            messagebox.showwarning("Warning", "Please connect to Arduino first.")
            return
        is_running = False
        safe_write_serial(ser, "STOP")
        self.append_console("STOP command sent.")
        if cycle_stats:
            self.calculate_and_display_average_cycle_stats()

    # save data (threaded)
    def save_data_to_csv(self):
        with data_lock:
            if not data:
                messagebox.showwarning("Warning", "No data to save.")
                return
            snapshot = list(data)  # copy to avoid race
        # disable the save button to prevent repeated clicks
        try:
            self.save_csv_button.config(state='disabled')
        except Exception:
            pass

        # log initiation
        self.append_console(f"Initiating CSV save of {len(snapshot)} rows...")
        def thread_save():
            try:
                # debug log file to trace save progress (helps when UI appears to hang)
                debug_log = os.path.join(DATA_DIR, "save_debug.log")
                def _dbg(msg):
                    try:
                        with open(debug_log, "a", encoding="utf-8") as _df:
                            _df.write(f"{datetime.now().isoformat()} - {msg}\n")
                    except Exception:
                        pass
                _dbg("thread_save started")
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                fname = os.path.join(DATA_DIR, f"measured_data_{ts}.csv")
                _dbg(f"creating directory: {os.path.dirname(fname)}")
                os.makedirs(os.path.dirname(fname), exist_ok=True)
                _dbg(f"opening file: {fname}")
                with open(fname, "w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    _dbg("writing header")
                    writer.writerow(["Measured Voltage (V)", "Current (A)"])
                    _dbg(f"writing {len(snapshot)} rows")
                    writer.writerows(snapshot)
                    _dbg("write complete")
                # schedule UI updates on main thread
                self.root.after(0, lambda: messagebox.showinfo("Saved", f"Data saved to:\n{fname}"))
                self.root.after(0, lambda: self.status_label.config(text=f"Data saved at {ts}"))
                # schedule console append on main thread (Tk is not thread-safe)
                self.root.after(0, lambda: self.append_console(f"Saved CSV: {fname}"))
                # re-enable save button
                self.root.after(0, lambda: self.save_csv_button.config(state='normal'))
            except Exception as e:
                _dbg(f"exception: {e}")
                # schedule error UI + re-enable save button
                self.root.after(0, lambda: messagebox.showerror("Error", f"Failed to save data: {e}"))
                self.root.after(0, lambda: self.append_console(f"[ERROR] Failed to save CSV: {e}"))
                self.root.after(0, lambda: self.save_csv_button.config(state='normal'))

        threading.Thread(target=thread_save, daemon=True).start()

    # save plot (threaded)
    def save_plot(self):
        # create a copy of current axes data then save in background
        with data_lock:
            snapshot = list(data)
        def thread_save_plot():
            try:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                fname = os.path.join(PLOTS_DIR, f"current_vs_measured_voltage_{ts}.png")
                os.makedirs(os.path.dirname(fname), exist_ok=True)

                # Prepare a temporary figure for saving (so UI remains consistent)
                fig_save = plt.figure(figsize=(10,8))
                ax_save = fig_save.add_subplot(111)
                ax_save.set_xlabel('Measured Voltage (V)', fontsize=12)
                ax_save.set_ylabel('Current (A)', fontsize=12)
                ax_save.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
                ax_save.grid(True, alpha=0.3)

                if snapshot:
                    smoothed = moving_average(snapshot, MOVING_AVG_WINDOW)
                    v, i = zip(*smoothed)
                    ax_save.plot(v, i, 'b-', linewidth=2, label='Current vs Measured Voltage')

                    # annotate stats
                    try:
                        current_np = np.array(i)
                        max_current_plot = np.max(current_np)
                        min_current_plot = np.min(current_np)
                        max_idx_plot = int(np.argmax(current_np))
                        min_idx_plot = int(np.argmin(current_np))
                        voltage_at_max_current_plot = v[max_idx_plot]
                        voltage_at_min_current_plot = v[min_idx_plot]
                        ax_save.text(0.02, 0.98, f'Max I: {max_current_plot:.6e} A (at {voltage_at_max_current_plot:.4f} V)',
                                     transform=ax_save.transAxes, verticalalignment='top',
                                     bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=0.6, alpha=0.8), fontsize=8)
                        ax_save.text(0.02, 0.90, f'Min I: {min_current_plot:.6e} A (at {voltage_at_min_current_plot:.4f} V)',
                                     transform=ax_save.transAxes, verticalalignment='top',
                                     bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=0.6, alpha=0.8), fontsize=8)
                    except Exception:
                        pass

                # timestamp overlay (bottom-right small)
                timestamp_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ax_save.text(0.98, 0.02, timestamp_text, transform=ax_save.transAxes,
                             ha='right', va='bottom', fontsize=8,
                             bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.7))

                fig_save.tight_layout()
                fig_save.savefig(fname, dpi=300, bbox_inches='tight')
                plt.close(fig_save)

                self.root.after(0, lambda: messagebox.showinfo("Saved Plot", f"Plot saved to:\n{fname}"))
                self.root.after(0, lambda: self.append_console(f"Plot saved to '{fname}'"))
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Error", f"Failed to save plot: {e}"))
                self.append_console(f"[ERROR] Failed to save plot: {e}")

        threading.Thread(target=thread_save_plot, daemon=True).start()

    # reset data
    def reset_plot_data(self):
        with data_lock:
            data.clear()
            all_cycles_data.clear()
            cycle_stats.clear()
        self.ax.clear()
        self.ax.set_xlabel('Measured Voltage (V)', fontsize=12)
        self.ax.set_ylabel('Current (A)', fontsize=12)
        self.ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
        self.ax.grid(True, alpha=0.3)
        self.line_plot, = self.ax.plot([], [], 'b-', linewidth=2, label='Current vs Measured Voltage')
        self.canvas.draw_idle()
        self.status_label.config(text="Ready - Data reset")
        messagebox.showinfo("Reset", "Plot data and cycle statistics reset.")
        self.append_console("Data and stats reset by user.")

    # update plot (called by FuncAnimation)
    def update_plot(self, frame):
        with data_lock:
            if not data:
                return
            smoothed = moving_average(data, MOVING_AVG_WINDOW)
            voltages, currents = zip(*smoothed)
        self.ax.clear()
        self.ax.plot(voltages, currents, 'b-', linewidth=2, label='Current vs Measured Voltage')
        self.ax.set_xlabel('Measured Voltage (V)', fontsize=12)
        self.ax.set_ylabel('Current (A)', fontsize=12)
        self.ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
        self.ax.grid(True, alpha=0.3)
        self.ax.legend()
        try:
            current_np = np.array(currents)
            max_current_plot = np.max(current_np)
            min_current_plot = np.min(current_np)
            max_idx_plot = int(np.argmax(current_np))
            min_idx_plot = int(np.argmin(current_np))
            voltage_at_max_current_plot = voltages[max_idx_plot]
            voltage_at_min_current_plot = voltages[min_idx_plot]
            self.ax.text(0.02, 0.98, f'Max I: {max_current_plot:.6e} A (at {voltage_at_max_current_plot:.4f} V)',
                         transform=self.ax.transAxes, verticalalignment='top',
                         bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=0.6, alpha=0.8), fontsize=8)
            self.ax.text(0.02, 0.90, f'Min I: {min_current_plot:.6e} A (at {voltage_at_min_current_plot:.4f} V)',
                         transform=self.ax.transAxes, verticalalignment='top',
                         bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=0.6, alpha=0.8), fontsize=8)
        except Exception:
            pass
        self.canvas.draw_idle()

    # periodic queue processing
    def process_queues(self):
        while not serial_queue.empty():
            try:
                item = serial_queue.get_nowait()
            except queue.Empty:
                break
            if item[0] == "DATA":
                _, v, i = item
                with data_lock:
                    data.append((v, i))
                self.check_cycle_detection(v, i)
            elif item[0] == "MSG":
                _, text = item
                self.append_console(text)
        while not log_queue.empty():
            try:
                l = log_queue.get_nowait()
                self.append_console(l)
            except queue.Empty:
                break
        self.root.after(200, self.process_queues)

    # cycle detection (same logic)
    def check_cycle_detection(self, measured_voltage2, current):
        if not hasattr(self, "_current_cycle_buffer"):
            self._current_cycle_buffer = []
            self._in_forward_sweep = False
            self._last_voltage = -float('inf')
            s = self.voltage_sweep_combobox.get()
            sweep = VOLTAGE_SWEEP_RANGES.get(s, None)
            if sweep:
                self._pot_low = sweep["potential_low"]
                self._pot_high = sweep["potential_high"]
            else:
                self._pot_low = 0.0
                self._pot_high = 1.0
        self._current_cycle_buffer.append((measured_voltage2, current))
        if (not self._in_forward_sweep) and measured_voltage2 >= self._pot_low and measured_voltage2 > self._last_voltage:
            self._in_forward_sweep = True
        if self._in_forward_sweep and measured_voltage2 < self._last_voltage and self._last_voltage >= self._pot_high * 0.9:
            if self._current_cycle_buffer:
                all_cycles_data.append(list(self._current_cycle_buffer))
                process_cycle_data(self._current_cycle_buffer)
                self._current_cycle_buffer = []
            self._in_forward_sweep = False
        self._last_voltage = measured_voltage2

    def calculate_and_display_average_cycle_stats(self):
        if not cycle_stats:
            messagebox.showinfo("Cycle Stats", "No complete cycles detected to average.")
            return
        avg_max_current = np.mean([s['max_current'] for s in cycle_stats])
        avg_min_current = np.mean([s['min_current'] for s in cycle_stats])
        avg_voltage_at_max_current = np.mean([s['voltage_at_max_current'] for s in cycle_stats])
        avg_voltage_at_min_current = np.mean([s['voltage_at_min_current'] for s in cycle_stats])
        avg_ratio = np.mean([s['ratio'] for s in cycle_stats if s['ratio'] != float('inf')])
        stats_message = (
            f"--- Average Statistics Over {len(cycle_stats)} Cycles ---\n"
            f"Average Max Current: {avg_max_current:.6e} A\n"
            f"Average Min Current: {avg_min_current:.6e} A\n"
            f"Average Voltage at Max Current: {avg_voltage_at_max_current:.4f} V\n"
            f"Average Voltage at Min Current: {avg_voltage_at_min_current:.4f} V\n"
            f"Average Max/Min Current Ratio: {avg_ratio:.4f}"
        )
        messagebox.showinfo("Average Cycle Statistics", stats_message)
        self.append_console("Average cycle stats calculated.")

# -------------------------
# App run & closing
# -------------------------
def main():
    root = tk.Tk()
    app = PotentiostatGUI(root)
    root.protocol("WM_DELETE_WINDOW", lambda: on_closing(app, root))
    root.mainloop()

def on_closing(app, root):
    try:
        app.stop_event.set()
        time.sleep(0.2)
        if ser and getattr(ser, "is_open", False):
            ser.close()
    except Exception:
        pass
    root.destroy()

if __name__ == "__main__":
    main()
