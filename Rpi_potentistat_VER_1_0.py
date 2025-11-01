#!/usr/bin/env python3
"""
Potentiostat GUI (Raspberry Pi compatible)
Features:
 - Connect / Disconnect (auto-detect serial port; editable)
 - Send parameters to Arduino (SET SCAN_RATE, SET POT_LOW, SET POT_HIGH, SET PULSES, SET RESISTOR)
 - Start / Stop waveform
 - Live Matplotlib plot embedded in Tkinter
 - Console log panel for messages
 - Save CSV and PNG (saved into ./data and ./plots subfolders)
 - Moving average smoothing, cycle detection, per-cycle stats and average stats
"""

import os
import threading
import time
import csv
from datetime import datetime
import serial
import serial.tools.list_ports
import tkinter as tk
from tkinter import ttk, messagebox
import numpy as np
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.animation import FuncAnimation

# -------------------------
# Config / Globals
# -------------------------
BAUDRATE = 9600
ser = None
ser_lock = threading.Lock()

data = []                 # list of (measured_voltage, current)
data_lock = threading.Lock()
is_running = False
reader_thread = None

window_size = 5           # moving average window (same as original)
all_cycles_data = []
cycle_stats = []

# Resistances & sweep ranges (same mapping as original)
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

# Directories for storing results (created next to script file)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
PLOTS_DIR = os.path.join(BASE_DIR, "plots")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PLOTS_DIR, exist_ok=True)

# Matplotlib variables (initialized later)
fig = None
ax = None
canvas = None
toolbar = None
ani = None

# -------------------------
# Serial utilities
# -------------------------
def auto_detect_arduino():
    """
    Try to find Arduino-like serial device.
    If your port doesn't show up, edit this function to return a fixed port string.
    """
    ports = serial.tools.list_ports.comports()
    for p in ports:
        desc = (p.description or "").lower()
        if "arduino" in desc or "usb serial" in desc or "ch340" in desc or "cp210" in desc:
            return p.device
    # fallback: return first ttyUSB/ttyACM if exists
    for p in ports:
        if p.device.startswith("/dev/ttyUSB") or p.device.startswith("/dev/ttyACM"):
            return p.device
    return None

# NOTE: if you want to force a port, replace auto_detect_arduino() usage with a string like "/dev/ttyUSB0" or "COM3"

def connect_arduino(port=None):
    global ser
    try:
        if port is None:
            port = auto_detect_arduino()
            # You can override detection by assigning: port = "/dev/ttyUSB0"
        if not port:
            log_console("No serial port found. Edit detection or plug in the Arduino.")
            messagebox.showerror("Connection Error", "No Arduino found. Check USB connection.")
            return
        with ser_lock:
            ser = serial.Serial(port, BAUDRATE, timeout=1)
        time.sleep(2)  # allow Arduino to reset
        # Read initial greeting (if any)
        greeting = ser.readline().decode(errors="ignore").strip()
        log_console(f"Connected to {port}")
        if greeting:
            log_console("Arduino: " + greeting)
        connection_status.config(text=f"Connected: {port}", foreground="green")
    except Exception as e:
        log_console(f"Connection failed: {e}")
        messagebox.showerror("Connection Error", str(e))
        connection_status.config(text="Disconnected", foreground="red")

def disconnect_arduino():
    global ser, is_running
    is_running = False
    with ser_lock:
        try:
            if ser:
                ser.close()
                ser = None
                log_console("Disconnected from Arduino.")
                connection_status.config(text="Disconnected", foreground="red")
                return
        except Exception as e:
            log_console(f"Error during disconnect: {e}")

def send_command(cmd):
    """
    Write a command to Arduino and optionally read immediate response line.
    """
    global ser
    with ser_lock:
        if not ser or not ser.is_open:
            log_console("Attempted to send while not connected.")
            messagebox.showwarning("Warning", "Please connect to Arduino first.")
            return None
        try:
            ser.write((cmd + "\n").encode())
            log_console("→ " + cmd)
            # small wait and try to read echoed response (some commands echo)
            time.sleep(0.15)
            resp = ser.readline().decode(errors="ignore").strip()
            if resp:
                log_console("Arduino: " + resp)
            return resp
        except Exception as e:
            log_console(f"Serial write error: {e}")
            return None

# -------------------------
# Console logging (thread-safe to Tk Text)
# -------------------------
console_lock = threading.Lock()
def log_console(msg):
    with console_lock:
        console_text.configure(state=tk.NORMAL)
        console_text.insert(tk.END, f"{datetime.now().strftime('%H:%M:%S')}  {msg}\n")
        console_text.see(tk.END)
        console_text.configure(state=tk.DISABLED)

# -------------------------
# Parameter sending
# -------------------------
def send_parameters():
    if not ser:
        messagebox.showwarning("Warning", "Please connect to Arduino first.")
        return
    try:
        scan_rate = scan_rate_entry.get().strip()
        num_pulses = num_pulses_entry.get().strip()

        selected_sweep = voltage_sweep_combobox.get()
        sweep_values = VOLTAGE_SWEEP_RANGES.get(selected_sweep)
        if sweep_values is None:
            messagebox.showerror("Error", "Please select a valid Voltage Sweep Range.")
            return
        potential_low = sweep_values["potential_low"]
        potential_high = sweep_values["potential_high"]

        selected_gain = resistor_value_combobox.get()
        resistor_val = RESISTOR_GAINS.get(selected_gain)
        if resistor_val is None:
            messagebox.showerror("Error", "Please select a valid Resistor Gain.")
            return

        commands = [
            f"SET SCAN_RATE {scan_rate}",
            f"SET POT_LOW {potential_low}",
            f"SET POT_HIGH {potential_high}",
            f"SET PULSES {num_pulses}",
            f"SET RESISTOR {resistor_val}"
        ]
        for cmd in commands:
            send_command(cmd)
        messagebox.showinfo("Parameters", "Parameters sent to Arduino!")
    except Exception as e:
        messagebox.showerror("Error", str(e))

# -------------------------
# Reader thread & data handling
# -------------------------
def start_waveform():
    global is_running, data, all_cycles_data, cycle_stats, reader_thread
    if not ser:
        messagebox.showwarning("Warning", "Please connect to Arduino first.")
        return
    # reset data
    with data_lock:
        data = []
        all_cycles_data = []
        cycle_stats = []
    # Start reader thread
    is_running = True
    send_command("START")
    log_console("Waveform generation started.")
    reader_thread = threading.Thread(target=read_data_thread, daemon=True)
    reader_thread.start()
    messagebox.showinfo("Waveform", "Waveform generation started!")

def stop_waveform():
    global is_running
    if not ser:
        messagebox.showwarning("Warning", "Please connect to Arduino first.")
        return
    is_running = False
    send_command("STOP")
    log_console("STOP sent to Arduino.")
    messagebox.showinfo("Waveform", "Waveform generation stopped!")
    # after stopping, if cycles exist show average
    if cycle_stats:
        calculate_and_display_average_cycle_stats()

def read_data_thread():
    """
    Continuously read serial lines while is_running is True.
    Append parsed DATA lines into global data list.
    Also perform cycle detection per original logic and collect cycles.
    """
    global data, all_cycles_data, cycle_stats
    current_cycle_data = []
    in_forward_sweep = False
    last_voltage = -float('inf')

    # Read detection sweep range from GUI
    selected_sweep = voltage_sweep_combobox.get()
    sweep_values = VOLTAGE_SWEEP_RANGES.get(selected_sweep)
    if sweep_values:
        pot_low = sweep_values["potential_low"]
        pot_high = sweep_values["potential_high"]
    else:
        pot_low, pot_high = 0.0, 1.0

    try:
        while is_running:
            with ser_lock:
                if not ser or not ser.is_open:
                    break
                line = ser.readline().decode(errors="ignore").strip()
            if not line:
                continue
            log_console("Arduino: " + line)
            if line.startswith("DATA,"):
                parts = line.split(',')
                if len(parts) == 3:
                    try:
                        measured_voltage2 = float(parts[1])
                        current_val = float(parts[2])
                        with data_lock:
                            data.append((measured_voltage2, current_val))
                            current_cycle_data.append((measured_voltage2, current_val))

                        # cycle detection (same logic as original)
                        if (not in_forward_sweep) and (measured_voltage2 >= pot_low) and (measured_voltage2 > last_voltage):
                            in_forward_sweep = True
                        if in_forward_sweep and (measured_voltage2 < last_voltage) and (last_voltage >= pot_high * 0.9):
                            # end of forward sweep -> complete cycle
                            if current_cycle_data:
                                with data_lock:
                                    all_cycles_data.append(list(current_cycle_data))
                                process_cycle_data(current_cycle_data)
                                current_cycle_data = []
                            in_forward_sweep = False
                        last_voltage = measured_voltage2
                    except ValueError:
                        log_console(f"Invalid DATA format: {line}")
            elif "stopped" in line.lower():
                log_console("Arduino indicated stop.")
                break
            else:
                # other messages (SET acknowledgements etc.) already logged above
                pass
    except Exception as e:
        log_console(f"Error in read thread: {e}")
    finally:
        # process leftover cycle
        if current_cycle_data:
            with data_lock:
                all_cycles_data.append(list(current_cycle_data))
            process_cycle_data(current_cycle_data)

# -------------------------
# Data processing & stats
# -------------------------
def process_cycle_data(cycle_data):
    global cycle_stats
    if not cycle_data:
        return
    voltages, currents = zip(*cycle_data)
    currents_np = np.array(currents)
    max_current = float(np.max(currents_np))
    min_current = float(np.min(currents_np))
    max_idx = int(np.argmax(currents_np))
    min_idx = int(np.argmin(currents_np))
    voltage_at_max = float(voltages[max_idx])
    voltage_at_min = float(voltages[min_idx])
    ratio = max_current / min_current if min_current != 0 else float('inf')

    cycle_stats.append({
        'max_current': max_current,
        'min_current': min_current,
        'voltage_at_max_current': voltage_at_max,
        'voltage_at_min_current': voltage_at_min,
        'ratio': ratio
    })
    status_label.config(text=f"Cycle {len(cycle_stats)}: Max I={max_current:.6f}A, Min I={min_current:.6f}A")

def calculate_and_display_average_cycle_stats():
    if not cycle_stats:
        messagebox.showinfo("Cycle Stats", "No complete cycles detected to average.")
        return
    avg_max = np.mean([s['max_current'] for s in cycle_stats])
    avg_min = np.mean([s['min_current'] for s in cycle_stats])
    avg_vmax = np.mean([s['voltage_at_max_current'] for s in cycle_stats])
    avg_vmin = np.mean([s['voltage_at_min_current'] for s in cycle_stats])
    avg_ratio = np.mean([s['ratio'] for s in cycle_stats if s['ratio'] != float('inf')])
    msg = (
        f"--- Average Statistics Over {len(cycle_stats)} Cycles ---\n"
        f"Average Max Current: {avg_max:.6f} A\n"
        f"Average Min Current: {avg_min:.6f} A\n"
        f"Average Voltage at Max Current: {avg_vmax:.4f} V\n"
        f"Average Voltage at Min Current: {avg_vmin:.4f} V\n"
        f"Average Max/Min Current Ratio: {avg_ratio:.4f}"
    )
    messagebox.showinfo("Average Cycle Statistics", msg)
    log_console("Average cycle stats shown.")

# -------------------------
# Plot update (FuncAnimation)
# -------------------------
def moving_average(d, w):
    if len(d) < w:
        return d
    sm = []
    for i in range(len(d)):
        if i < w - 1:
            sm.append(d[i])
        else:
            window = d[i - w + 1:i + 1]
            avg_v = sum(x[0] for x in window) / w
            avg_i = sum(x[1] for x in window) / w
            sm.append((avg_v, avg_i))
    return sm

def update_plot(frame):
    with data_lock:
        local_data = list(data)
    if not local_data:
        return
    smoothed = moving_average(local_data, window_size)
    xs, ys = zip(*smoothed)
    ax.clear()
    ax.plot(xs, ys, 'b-', linewidth=2, label='Current vs Measured Voltage')
    ax.set_xlabel('Measured Voltage (V)', fontsize=12)
    ax.set_ylabel('Current (A)', fontsize=12)
    ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
    ax.grid(True, alpha=0.3)
    # overlay stats box
    try:
        cur_np = np.array(ys)
        max_i = float(np.max(cur_np))
        min_i = float(np.min(cur_np))
        max_idx = int(np.argmax(cur_np))
        min_idx = int(np.argmin(cur_np))
        vol_at_max = xs[max_idx]
        vol_at_min = xs[min_idx]
        ax.text(0.02, 0.98,
                f'Max I: {max_i:.6f} A (at {vol_at_max:.4f} V)',
                transform=ax.transAxes, verticalalignment='top',
                bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=1, alpha=0.8))
        ax.text(0.02, 0.90,
                f'Min I: {min_i:.6f} A (at {vol_at_min:.4f} V)',
                transform=ax.transAxes, verticalalignment='top',
                bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=1, alpha=0.8))
    except Exception:
        pass
    # small timestamp in top-right (non-intrusive)
    ax.text(0.98, 0.98, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            transform=ax.transAxes, horizontalalignment='right', verticalalignment='top',
            fontsize=8, color='gray', alpha=0.7)
    if canvas:
        canvas.draw_idle()

# -------------------------
# Save / Reset / Export
# -------------------------
def save_plot():
    # Save the current figure to PLOTS_DIR with timestamp
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = os.path.join(PLOTS_DIR, f"current_vs_measured_voltage_{ts}.png")
    try:
        # Ensure the plot is rendered once before saving
        update_plot(None)
        fig.savefig(fname, dpi=300, bbox_inches='tight')
        messagebox.showinfo("Save Plot", f"Plot saved as '{os.path.relpath(fname, BASE_DIR)}'.")
        log_console(f"Plot saved: {fname}")
    except Exception as e:
        messagebox.showerror("Error", f"Failed to save plot: {e}")

def save_data_to_csv():
    with data_lock:
        if not data:
            messagebox.showwarning("Warning", "No data to save.")
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = os.path.join(DATA_DIR, f"measured_data_{ts}.csv")
        try:
            with open(fname, 'w', newline='') as csvfile:
                csv_writer = csv.writer(csvfile)
                csv_writer.writerow(['Measured Voltage (V)', 'Current (A)'])
                for row in data:
                    csv_writer.writerow(row)
            messagebox.showinfo("Save Data", f"Data saved to '{os.path.relpath(fname, BASE_DIR)}'.")
            log_console(f"Data saved: {fname}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save data: {e}")

def reset_plot_data():
    global data, all_cycles_data, cycle_stats
    with data_lock:
        data = []
        all_cycles_data = []
        cycle_stats = []
    if ax:
        ax.clear()
        ax.set_xlabel('Measured Voltage (V)', fontsize=12)
        ax.set_ylabel('Current (A)', fontsize=12)
        ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
        ax.grid(True, alpha=0.3)
        canvas.draw_idle()
    status_label.config(text="Ready - Data reset")
    messagebox.showinfo("Reset", "Plot data and cycle statistics reset.")
    log_console("Data & stats reset.")

# -------------------------
# Build GUI
# -------------------------
root = tk.Tk()
root.title("Arduino Electrochemical Interface")
root.geometry("1400x900")

style = ttk.Style()
style.configure('TFrame', background='#f0f0f0')
style.configure('TLabel', background='#f0f0f0', font=('Arial', 10))
style.configure('TButton', font=('Arial', 10))
style.configure('TCombobox', font=('Arial', 10))

main_container = ttk.Frame(root, padding="12")
main_container.pack(fill=tk.BOTH, expand=True)

# Left control panel
left_panel = ttk.LabelFrame(main_container, text="Control Panel", padding="12")
left_panel.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))

# Right plot panel
right_panel = ttk.LabelFrame(main_container, text="Real-time Plot", padding="12")
right_panel.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

# Connection status
connection_frame = ttk.Frame(left_panel)
connection_frame.pack(fill=tk.X, pady=(0, 8))
ttk.Label(connection_frame, text="Connection Status:", font=('Arial', 11, 'bold')).pack(anchor=tk.W)
connection_status = ttk.Label(connection_frame, text="Disconnected", foreground="red", font=('Arial', 10, 'bold'))
connection_status.pack(anchor=tk.W, pady=(4, 0))

# Input fields
input_frame = ttk.Frame(left_panel)
input_frame.pack(fill=tk.X, pady=(6, 12))

ttk.Label(input_frame, text="COM Port:").grid(row=0, column=0, sticky=tk.W, pady=4)
com_port_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
com_port_entry.grid(row=0, column=1, sticky=tk.W, padx=(8,0), pady=4)
# Prefill with auto-detected port (user can edit). If you prefer to force a specific port,
# replace auto_detect_arduino() with a string like "/dev/ttyUSB0" or "COM3".
detected = auto_detect_arduino()
if detected:
    com_port_entry.insert(0, detected)
else:
    com_port_entry.insert(0, "")  # leave blank to allow detection on Connect

ttk.Label(input_frame, text="Scan Rate (mV/s):").grid(row=1, column=0, sticky=tk.W, pady=4)
scan_rate_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
scan_rate_entry.grid(row=1, column=1, sticky=tk.W, padx=(8,0), pady=4)
scan_rate_entry.insert(0, "100")

ttk.Label(input_frame, text="Voltage Sweep Range:").grid(row=2, column=0, sticky=tk.W, pady=4)
voltage_sweep_combobox = ttk.Combobox(input_frame, values=list(VOLTAGE_SWEEP_RANGES.keys()), width=18, font=('Arial', 10), state="readonly")
voltage_sweep_combobox.grid(row=2, column=1, sticky=tk.W, padx=(8,0), pady=4)
voltage_sweep_combobox.set("-0.5V to +0.5V")

ttk.Label(input_frame, text="Number of Pulses:").grid(row=3, column=0, sticky=tk.W, pady=4)
num_pulses_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
num_pulses_entry.grid(row=3, column=1, sticky=tk.W, padx=(8,0), pady=4)
num_pulses_entry.insert(0, "5")

ttk.Label(input_frame, text="Resistor Gain:").grid(row=4, column=0, sticky=tk.W, pady=4)
resistor_value_combobox = ttk.Combobox(input_frame, values=list(RESISTOR_GAINS.keys()), width=18, font=('Arial', 10), state="readonly")
resistor_value_combobox.grid(row=4, column=1, sticky=tk.W, padx=(8,0), pady=4)
resistor_value_combobox.set("Gain1 (330Ω)")

# Buttons
button_frame = ttk.Frame(left_panel)
button_frame.pack(fill=tk.X, pady=(6,6))

connect_button = ttk.Button(button_frame, text="Connect", command=lambda: (connect_arduino(com_port_entry.get() or None)))
connect_button.pack(fill=tk.X, pady=2)
disconnect_button = ttk.Button(button_frame, text="Disconnect", command=disconnect_arduino)
disconnect_button.pack(fill=tk.X, pady=2)
send_button = ttk.Button(button_frame, text="Send Parameters", command=send_parameters)
send_button.pack(fill=tk.X, pady=2)
start_button = ttk.Button(button_frame, text="Start Waveform", command=start_waveform)
start_button.pack(fill=tk.X, pady=2)
stop_button = ttk.Button(button_frame, text="Stop Waveform", command=stop_waveform)
stop_button.pack(fill=tk.X, pady=2)
save_button = ttk.Button(button_frame, text="Save Plot", command=save_plot)
save_button.pack(fill=tk.X, pady=2)
reset_button = ttk.Button(button_frame, text="Reset Data", command=reset_plot_data)
reset_button.pack(fill=tk.X, pady=2)
save_csv_button = ttk.Button(button_frame, text="Save Data to CSV", command=save_data_to_csv)
save_csv_button.pack(fill=tk.X, pady=2)

# Status label at bottom left
status_label = ttk.Label(left_panel, text="Ready - Connect to Arduino to begin", font=('Arial', 9), foreground="blue")
status_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(8,0))

# Console (multi-line read-only)
console_frame = ttk.LabelFrame(left_panel, text="Console / Log", padding=6)
console_frame.pack(fill=tk.BOTH, expand=False, pady=(8,0))
console_text = tk.Text(console_frame, height=12, width=40, state=tk.DISABLED)
console_text.pack(fill=tk.BOTH, expand=True)

# Plot setup in right panel
fig, ax = plt.subplots(figsize=(10, 8))
ax.set_xlabel('Measured Voltage (V)', fontsize=12)
ax.set_ylabel('Current (A)', fontsize=12)
ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
ax.grid(True, alpha=0.3)

canvas = FigureCanvasTkAgg(fig, master=right_panel)
canvas_widget = canvas.get_tk_widget()
canvas_widget.pack(fill=tk.BOTH, expand=True)

toolbar = NavigationToolbar2Tk(canvas, right_panel)
toolbar.update()
canvas_widget.pack(fill=tk.BOTH, expand=True)

# Animation for updating plot (1 s interval like original)
ani = FuncAnimation(fig, update_plot, interval=1000, cache_frame_data=False)

# Graceful close
def on_closing():
    if messagebox.askokcancel("Quit", "Do you want to quit?"):
        disconnect_arduino()
        root.destroy()

root.protocol("WM_DELETE_WINDOW", on_closing)

# Start GUI
root.mainloop()
