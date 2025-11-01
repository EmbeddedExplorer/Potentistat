import os
import serial
import serial.tools.list_ports
import threading
import time
import csv
import matplotlib
matplotlib.use("Agg")  # Prevent GUI thread crash on save
import matplotlib.pyplot as plt
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox

# ============================================================
# CONFIGURATION
# ============================================================
BAUDRATE = 9600
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
CSV_DIR = os.path.join(DATA_DIR, "csv_data")
PLOT_DIR = os.path.join(DATA_DIR, "plots")
os.makedirs(CSV_DIR, exist_ok=True)
os.makedirs(PLOT_DIR, exist_ok=True)

# ============================================================
# GUI APPLICATION CLASS
# ============================================================
class PotentiostatGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Potentiostat Controller (v1.3)")
        self.serial_port = None
        self.is_collecting = False
        self.data_lock = threading.Lock()
        self.voltages = []
        self.currents = []
        self.thread = None

        # ------------------ GUI Layout ------------------
        self.build_gui()

    def build_gui(self):
        frame = ttk.LabelFrame(self.root, text="Connection")
        frame.grid(row=0, column=0, padx=10, pady=5, sticky="ew")

        ttk.Label(frame, text="Port:").grid(row=0, column=0)
        self.port_combo = ttk.Combobox(frame, width=20, values=self.list_serial_ports())
        self.port_combo.grid(row=0, column=1, padx=5)
        if self.port_combo["values"]:
            self.port_combo.current(0)

        ttk.Button(frame, text="Refresh", command=self.refresh_ports).grid(row=0, column=2, padx=5)
        ttk.Button(frame, text="Connect", command=self.connect_serial).grid(row=0, column=3, padx=5)
        ttk.Button(frame, text="Disconnect", command=self.disconnect_serial).grid(row=0, column=4, padx=5)

        # Parameter Frame
        param_frame = ttk.LabelFrame(self.root, text="Parameters")
        param_frame.grid(row=1, column=0, padx=10, pady=5, sticky="ew")

        labels = ["Scan Rate (mV/s)", "Potential Low (V)", "Potential High (V)", "Pulses", "Resistor (Ω)"]
        defaults = [100.0, 0.0, 5.0, 2, 10000]
        self.param_entries = []

        for i, (lbl, val) in enumerate(zip(labels, defaults)):
            ttk.Label(param_frame, text=lbl).grid(row=i, column=0, sticky="e", padx=5)
            entry = ttk.Entry(param_frame, width=10)
            entry.insert(0, str(val))
            entry.grid(row=i, column=1, padx=5, pady=2)
            self.param_entries.append(entry)

        ttk.Button(param_frame, text="Send Parameters", command=self.send_parameters).grid(row=0, column=2, rowspan=2, padx=10)
        ttk.Button(param_frame, text="Start Waveform", command=self.start_waveform).grid(row=2, column=2, rowspan=2, padx=10)
        ttk.Button(param_frame, text="Stop Waveform", command=self.stop_waveform).grid(row=4, column=2, padx=10)

        # Data control frame
        control_frame = ttk.LabelFrame(self.root, text="Data Control")
        control_frame.grid(row=2, column=0, padx=10, pady=5, sticky="ew")

        ttk.Button(control_frame, text="Reset Data", command=self.reset_data).grid(row=0, column=0, padx=5)
        ttk.Button(control_frame, text="Save Plot (PNG)", command=self.save_plot).grid(row=0, column=1, padx=5)
        ttk.Button(control_frame, text="Save Data (CSV)", command=self.save_csv_threaded).grid(row=0, column=2, padx=5)

        # Status box
        self.status_text = tk.Text(self.root, height=10, width=70)
        self.status_text.grid(row=3, column=0, padx=10, pady=5)
        self.status("Application started.")

    # ============================================================
    # SERIAL CONNECTION
    # ============================================================
    def list_serial_ports(self):
        ports = [port.device for port in serial.tools.list_ports.comports()]
        # >>> If auto-detection fails, manually set COM port here (e.g. "COM3" or "/dev/ttyUSB0")
        return ports or ["COM3"]

    def refresh_ports(self):
        self.port_combo["values"] = self.list_serial_ports()
        self.status("Ports refreshed.")

    def connect_serial(self):
        try:
            port = self.port_combo.get()
            self.serial_port = serial.Serial(port, BAUDRATE, timeout=1)
            time.sleep(2)
            self.status(f"Connected to {port}")
            self.status(self.serial_port.readline().decode().strip())
        except Exception as e:
            self.status(f"Connection error: {e}")

    def disconnect_serial(self):
        try:
            if self.serial_port and self.serial_port.is_open:
                self.serial_port.close()
                self.status("Serial disconnected.")
        except Exception as e:
            self.status(f"Error: {e}")

    # ============================================================
    # COMMANDS TO ARDUINO
    # ============================================================
    def send_cmd(self, cmd):
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.write((cmd + "\n").encode())
            self.status(f"Sent: {cmd}")
        else:
            self.status("Serial not connected.")

    def send_parameters(self):
        names = ["SCAN_RATE", "POT_LOW", "POT_HIGH", "PULSES", "RESISTOR"]
        for name, entry in zip(names, self.param_entries):
            value = entry.get()
            self.send_cmd(f"SET {name} {value}")
            time.sleep(0.1)

    def start_waveform(self):
        if not self.serial_port:
            self.status("Not connected.")
            return
        self.voltages.clear()
        self.currents.clear()
        self.is_collecting = True
        self.send_cmd("START")
        self.thread = threading.Thread(target=self.collect_data, daemon=True)
        self.thread.start()

    def stop_waveform(self):
        self.send_cmd("STOP")
        self.is_collecting = False
        self.status("Waveform stopped.")

    # ============================================================
    # DATA COLLECTION
    # ============================================================
    def collect_data(self):
        while self.is_collecting and self.serial_port.is_open:
            try:
                line = self.serial_port.readline().decode().strip()
                if not line:
                    continue
                if line.startswith("DATA"):
                    _, v_str, i_str = line.split(",")
                    with self.data_lock:
                        self.voltages.append(float(v_str))
                        self.currents.append(float(i_str))
                elif "stopped" in line.lower():
                    self.status("Arduino finished.")
                    break
            except Exception as e:
                self.status(f"Data error: {e}")
                break
        self.is_collecting = False

    # ============================================================
    # SAVE DATA / PLOT
    # ============================================================
    def reset_data(self):
        with self.data_lock:
            self.voltages.clear()
            self.currents.clear()
        self.status("Data cleared.")

    def save_plot(self):
        if not self.voltages:
            messagebox.showinfo("Info", "No data to plot.")
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = os.path.join(PLOT_DIR, f"plot_{ts}.png")

        plt.figure(figsize=(8,6))
        plt.plot(self.voltages, self.currents, "b-")
        plt.xlabel("Voltage (V)")
        plt.ylabel("Current (A)")
        plt.title("Potentiostat Data")
        plt.grid(True)
        plt.text(0.95, 0.01, ts, fontsize=8, ha='right', transform=plt.gca().transAxes)
        plt.tight_layout()
        plt.savefig(filename)
        plt.close()
        self.status(f"Plot saved: {filename}")

    def save_csv_threaded(self):
        t = threading.Thread(target=self.save_csv)
        t.start()

    def save_csv(self):
        if not self.voltages:
            messagebox.showinfo("Info", "No data to save.")
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = os.path.join(CSV_DIR, f"data_{ts}.csv")

        with open(filename, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["Voltage (V)", "Current (A)"])
            with self.data_lock:
                for v, i in zip(self.voltages, self.currents):
                    writer.writerow([v, i])

        self.status(f"CSV saved: {filename}")

    # ============================================================
    # STATUS BOX HANDLER
    # ============================================================
    def status(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        self.status_text.insert(tk.END, f"[{ts}] {msg}\n")
        self.status_text.see(tk.END)
        print(msg)

# ============================================================
# MAIN PROGRAM
# ============================================================
if __name__ == "__main__":
    root = tk.Tk()
    app = PotentiostatGUI(root)
    root.mainloop()
