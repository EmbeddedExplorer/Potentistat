import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import serial
import serial.tools.list_ports
import threading
import time
import csv
import os
import matplotlib.pyplot as plt
from datetime import datetime
import numpy as np

class PotentiostatApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Raspberry Pi Potentiostat GUI")
        self.root.geometry("950x650")

        # Serial connection
        self.ser = None
        self.is_connected = False
        self.is_receiving = False
        self.data = []

        # UI setup
        self.create_widgets()
        self.detect_serial_ports()

    # ---------------- Serial ----------------
    def detect_serial_ports(self):
        self.port_combobox['values'] = [port.device for port in serial.tools.list_ports.comports()]
        if self.port_combobox['values']:
            self.port_combobox.current(0)

    def connect_serial(self):
        if not self.is_connected:
            port = self.port_combobox.get()
            try:
                self.ser = serial.Serial(port, 9600, timeout=1)
                self.is_connected = True
                self.connect_button.config(text="Disconnect", style="Danger.TButton")
                messagebox.showinfo("Connected", f"Connected to {port}")
            except serial.SerialException as e:
                messagebox.showerror("Error", f"Failed to connect: {e}")
        else:
            self.disconnect_serial()

    def disconnect_serial(self):
        if self.ser and self.ser.is_open:
            self.ser.close()
        self.is_connected = False
        self.connect_button.config(text="Connect", style="Success.TButton")
        messagebox.showinfo("Disconnected", "Serial port disconnected")

    # ---------------- GUI Layout ----------------
    def create_widgets(self):
        style = ttk.Style()
        style.configure("Success.TButton", background="green", foreground="white")
        style.configure("Danger.TButton", background="red", foreground="white")

        main_frame = ttk.Frame(self.root)
        main_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        # Serial frame
        serial_frame = ttk.LabelFrame(main_frame, text="Serial Connection")
        serial_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(serial_frame, text="Port:").pack(side=tk.LEFT, padx=5)
        self.port_combobox = ttk.Combobox(serial_frame, width=15, state="readonly")
        self.port_combobox.pack(side=tk.LEFT, padx=5)
        ttk.Button(serial_frame, text="Refresh", command=self.detect_serial_ports).pack(side=tk.LEFT, padx=5)
        self.connect_button = ttk.Button(serial_frame, text="Connect", style="Success.TButton", command=self.connect_serial)
        self.connect_button.pack(side=tk.LEFT, padx=5)

        # Data control buttons
        data_frame = ttk.LabelFrame(main_frame, text="Data Control")
        data_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Button(data_frame, text="Start Waveform", command=self.start_waveform).pack(side=tk.LEFT, padx=5)
        ttk.Button(data_frame, text="Stop Waveform", command=self.stop_waveform).pack(side=tk.LEFT, padx=5)
        ttk.Button(data_frame, text="Save Data (CSV)", command=self.save_csv_safe).pack(side=tk.LEFT, padx=5)
        ttk.Button(data_frame, text="Save Plot (PNG)", command=self.save_plot).pack(side=tk.LEFT, padx=5)

        # Data log
        self.text_box = tk.Text(main_frame, height=20)
        self.text_box.pack(fill=tk.BOTH, padx=5, pady=5, expand=True)

    # ---------------- Data Handling ----------------
    def start_waveform(self):
        if not self.is_connected:
            messagebox.showwarning("Warning", "Connect to a COM port first.")
            return
        self.is_receiving = True
        self.data = []
        threading.Thread(target=self.read_serial, daemon=True).start()
        messagebox.showinfo("Started", "Waveform data collection started.")

    def stop_waveform(self):
        self.is_receiving = False
        messagebox.showinfo("Stopped", "Waveform data collection stopped.")

    def read_serial(self):
        while self.is_receiving and self.ser and self.ser.is_open:
            try:
                line = self.ser.readline().decode('utf-8').strip()
                if line:
                    timestamp = datetime.now().strftime("%H:%M:%S")
                    self.data.append((timestamp, line))
                    self.text_box.insert(tk.END, f"{timestamp}: {line}\n")
                    self.text_box.see(tk.END)
            except Exception as e:
                print(f"Error reading serial: {e}")
                break

    # ---------------- Save Functions ----------------
    def save_csv_safe(self):
        """Thread-safe CSV saving to prevent UI freeze"""
        threading.Thread(target=self._save_csv_internal, daemon=True).start()

    def _save_csv_internal(self):
        try:
            if not self.data:
                messagebox.showwarning("Warning", "No data to save.")
                return

            folder = os.path.join(os.path.dirname(__file__), "data_csv")
            os.makedirs(folder, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = os.path.join(folder, f"data_{timestamp}.csv")

            # Writing CSV safely
            with open(filename, mode='w', newline='', encoding='utf-8') as file:
                writer = csv.writer(file)
                writer.writerow(["Time", "Value"])
                writer.writerows(self.data)

            messagebox.showinfo("Saved", f"CSV data saved to:\n{filename}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save CSV: {e}")

    def save_plot(self):
        """Save waveform plot as PNG"""
        if not self.data:
            messagebox.showwarning("Warning", "No data to plot.")
            return
        try:
            folder = os.path.join(os.path.dirname(__file__), "data_plots")
            os.makedirs(folder, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = os.path.join(folder, f"plot_{timestamp}.png")

            times = [d[0] for d in self.data]
            values = [float(d[1]) for d in self.data]

            plt.figure(figsize=(10, 6))
            plt.plot(values, label="Signal")
            plt.xlabel("Sample Index")
            plt.ylabel("Value")
            plt.title(f"Waveform Plot ({timestamp})")
            plt.legend()
            plt.grid(True)
            plt.tight_layout()
            plt.savefig(filename)
            plt.close()
            messagebox.showinfo("Saved", f"Plot saved as:\n{filename}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save plot: {e}")

# ---------------- Main ----------------
if __name__ == "__main__":
    root = tk.Tk()
    app = PotentiostatApp(root)
    root.mainloop()
