#!/usr/bin/env python3
import serial, serial.tools.list_ports, time, csv, threading, sys
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

baudrate = 9600
ser = None
run_flag = False
csv_file = None
csv_writer = None

# ---------- Serial helpers ----------
def find_arduino_port():
    ports = serial.tools.list_ports.comports()
    for p in ports:
        if "Arduino" in p.description or "USB Serial" in p.description:
            return p.device
    return None

def send_cmd(cmd):
    global ser
    if ser and ser.is_open:
        ser.write((cmd + "\n").encode())
        print("→", cmd)
        time.sleep(0.2)
    else:
        messagebox.showwarning("Warning", "Arduino not connected!")

# ---------- Connect / Disconnect ----------
def connect_arduino():
    global ser
    port = find_arduino_port()
    if not port:
        messagebox.showerror("Error", "No Arduino found.")
        return
    try:
        ser = serial.Serial(port, baudrate, timeout=1)
        time.sleep(2)
        greeting = ser.readline().decode().strip()
        status_var.set(f"Connected: {port}")
        if greeting:
            console_text.insert(tk.END, greeting + "\n")
    except Exception as e:
        messagebox.showerror("Error", str(e))

def disconnect_arduino():
    global ser, run_flag
    run_flag = False
    if ser:
        ser.close()
        ser = None
        status_var.set("Disconnected")

# ---------- Send parameters ----------
def send_parameters():
    try:
        scan = scan_rate_var.get()
        low = pot_low_var.get()
        high = pot_high_var.get()
        pulses = pulses_var.get()
        res = resistor_var.get()
        send_cmd(f"SET SCAN_RATE {scan}")
        send_cmd(f"SET POT_LOW {low}")
        send_cmd(f"SET POT_HIGH {high}")
        send_cmd(f"SET PULSES {pulses}")
        send_cmd(f"SET RESISTOR {res}")
        console_text.insert(tk.END, "Parameters sent.\n")
    except Exception as e:
        console_text.insert(tk.END, f"Error: {e}\n")

# ---------- Waveform thread ----------
def read_data():
    global csv_file, csv_writer, run_flag
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = open(f"potentiostat_data_{ts}.csv", "w", newline="")
    csv_writer = csv.writer(csv_file)
    csv_writer.writerow(["Timestamp", "Voltage (V)", "Current (A)"])
    voltages, currents = [], []

    send_cmd("START")
    run_flag = True
    console_text.insert(tk.END, "Waveform started.\n")

    while run_flag:
        if ser is None or not ser.is_open:
            break
        try:
            line = ser.readline().decode(errors="ignore").strip()
            if not line:
                continue
            if line.startswith("DATA"):
                _, v, i = line.split(",")
                voltage, current = float(v), float(i)
                csv_writer.writerow([datetime.now().strftime("%H:%M:%S.%f")[:-3], voltage, current])
                voltages.append(voltage)
                currents.append(current)
                line_plot.set_data(voltages, currents)
                ax.relim(); ax.autoscale_view()
                canvas.draw_idle()
            elif "stopped" in line.lower():
                console_text.insert(tk.END, "Waveform completed.\n")
                break
        except Exception as e:
            print("Read error:", e)
            break

    run_flag = False
    if csv_file:
        csv_file.close()
    send_cmd("STOP")

def start_waveform():
    if ser is None:
        messagebox.showwarning("Warning", "Connect to Arduino first!")
        return
    t = threading.Thread(target=read_data, daemon=True)
    t.start()

def stop_waveform():
    global run_flag
    run_flag = False
    send_cmd("STOP")
    console_text.insert(tk.END, "STOP sent.\n")

# ---------- GUI ----------
root = tk.Tk()
root.title("Raspberry Pi Potentiostat Controller")
root.geometry("900x600")

mainframe = ttk.Frame(root, padding=10)
mainframe.pack(fill=tk.BOTH, expand=True)

# Parameter frame
param_frame = ttk.LabelFrame(mainframe, text="Parameters", padding=10)
param_frame.grid(row=0, column=0, sticky="nw")

scan_rate_var = tk.StringVar(value="100.0")
pot_low_var = tk.StringVar(value="0.0")
pot_high_var = tk.StringVar(value="5.0")
pulses_var = tk.StringVar(value="2")
resistor_var = tk.StringVar(value="10000")

params = [("Scan rate (mV/s)", scan_rate_var),
          ("Potential low (V)", pot_low_var),
          ("Potential high (V)", pot_high_var),
          ("Pulses", pulses_var),
          ("Resistor (Ω)", resistor_var)]
for i, (label, var) in enumerate(params):
    ttk.Label(param_frame, text=label).grid(row=i, column=0, sticky="w")
    ttk.Entry(param_frame, textvariable=var, width=10).grid(row=i, column=1)

ttk.Button(param_frame, text="Send Parameters", command=send_parameters).grid(row=len(params), column=0, columnspan=2, pady=5)

# Control frame
ctrl_frame = ttk.LabelFrame(mainframe, text="Control", padding=10)
ctrl_frame.grid(row=1, column=0, sticky="nw")

ttk.Button(ctrl_frame, text="Connect", command=connect_arduino).grid(row=0, column=0, padx=5)
ttk.Button(ctrl_frame, text="Disconnect", command=disconnect_arduino).grid(row=0, column=1, padx=5)
ttk.Button(ctrl_frame, text="Start Waveform", command=start_waveform).grid(row=1, column=0, padx=5)
ttk.Button(ctrl_frame, text="Stop Waveform", command=stop_waveform).grid(row=1, column=1, padx=5)

status_var = tk.StringVar(value="Disconnected")
ttk.Label(ctrl_frame, textvariable=status_var, foreground="blue").grid(row=2, column=0, columnspan=2, pady=5)

# Console
console_frame = ttk.LabelFrame(mainframe, text="Console", padding=10)
console_frame.grid(row=2, column=0, sticky="sw")
console_text = tk.Text(console_frame, height=10, width=40)
console_text.pack()

# Plot frame
plot_frame = ttk.LabelFrame(mainframe, text="Live Plot", padding=10)
plot_frame.grid(row=0, column=1, rowspan=3, sticky="nsew")
mainframe.columnconfigure(1, weight=1)
mainframe.rowconfigure(2, weight=1)

fig = Figure(figsize=(6,4))
ax = fig.add_subplot(111)
ax.set_xlabel("Voltage (V)")
ax.set_ylabel("Current (A)")
ax.set_title("Potentiostat Live I–V Curve")
ax.grid(True)
line_plot, = ax.plot([], [], "b-")
canvas = FigureCanvasTkAgg(fig, master=plot_frame)
canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

root.protocol("WM_DELETE_WINDOW", lambda: (disconnect_arduino(), root.destroy()))
root.mainloop()
