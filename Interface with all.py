import tkinter as tk
from tkinter import messagebox, ttk
import serial
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.animation import FuncAnimation
import threading
import time
import csv
import numpy as np

# Global variables
ser = None
data = []
is_running = False
window_size = 5  # Size of the moving average window

# Variables to store cycle data and statistics
all_cycles_data = [] # To store data for each detected cycle
cycle_stats = [] # To store min/max current and voltage for each cycle

# Matplotlib figure and axes for embedding
fig, ax = None, None
canvas = None
toolbar = None
ani = None

# Resistor Gain Mapping
RESISTOR_GAINS = {
    "Gain1 (330Ω)": 330,
    "Gain2 (1.5kΩ)": 1500,
    "Gain3 (2kΩ)": 2000,
    "Gain4 (10kΩ)": 10000,
    "Gain5 (100kΩ)": 100000
}

# Voltage Sweep Range Mapping
VOLTAGE_SWEEP_RANGES = {
    "-0.5V to +0.5V": {"potential_low": 0, "potential_high": 1},
    "-1V to +1V": {"potential_low": 0, "potential_high": 2},
    "-1.5V to +1.5V": {"potential_low": 0, "potential_high": 3},
    "-2V to +2V": {"potential_low": 0, "potential_high": 4},
    "-2.5V to +2.5V": {"potential_low": 0, "potential_high": 5}
}

# Function to connect to Arduino
def connect_arduino(port):
    global ser
    try:
        ser = serial.Serial(port, 9600, timeout=1)
        messagebox.showinfo("Connection", f"Connected to Arduino on {port}!")
        connection_status.config(text=f"Connected: {port}", foreground="green")
    except Exception as e:
        messagebox.showerror("Connection Error", str(e))
        connection_status.config(text="Disconnected", foreground="red")

# Function to disconnect from Arduino
def disconnect_arduino():
    global ser
    if ser:
        ser.close()
        ser = None
        messagebox.showinfo("Disconnection", "Disconnected from Arduino!")
        connection_status.config(text="Disconnected", foreground="red")

# Function to send parameters to Arduino
def send_parameters():
    global ser
    if ser:
        try:
            scan_rate = scan_rate_entry.get()
            num_pulses = num_pulses_entry.get()
            
            # Get selected voltage sweep range
            selected_sweep_range_str = voltage_sweep_combobox.get()
            sweep_values = VOLTAGE_SWEEP_RANGES.get(selected_sweep_range_str)

            if sweep_values is None:
                messagebox.showerror("Error", "Please select a valid Voltage Sweep Range.")
                return
            
            potential_low = sweep_values["potential_low"]
            potential_high = sweep_values["potential_high"]

            # Get selected gain string from combobox
            selected_gain_str = resistor_value_combobox.get()
            resistor_value = RESISTOR_GAINS.get(selected_gain_str)

            if resistor_value is None:
                messagebox.showerror("Error", "Please select a valid Resistor Gain.")
                return

            print(f"Sending parameters: Scan Rate={scan_rate}, Pot Low={potential_low}, Pot High={potential_high}, Pulses={num_pulses}, Resistor={resistor_value}")
            commands = [
                f"SET SCAN_RATE {scan_rate}",
                f"SET POT_LOW {potential_low}",
                f"SET POT_HIGH {potential_high}",
                f"SET PULSES {num_pulses}",
                f"SET RESISTOR {resistor_value}"
            ]

            for command in commands:
                ser.write((command + '\n').encode())
                response = ser.readline().decode().strip()
                print(response)

            messagebox.showinfo("Parameters", "Parameters sent to Arduino!")
        except Exception as e:
            messagebox.showerror("Error", str(e))
    else:
        messagebox.showwarning("Warning", "Please connect to Arduino first.")

# Function to start waveform generation and data reading
def start_waveform():
    global ser, is_running, data, all_cycles_data, cycle_stats
    if ser:
        is_running = True
        data = [] # Clear data for new run
        all_cycles_data = [] # Clear cycle data for new run
        cycle_stats = [] # Clear cycle stats for new run
        ser.write(b"START\n")
        messagebox.showinfo("Waveform", "Waveform generation started!")
        # Start a thread to read data from Arduino
        threading.Thread(target=read_data, daemon=True).start()
    else:
        messagebox.showwarning("Warning", "Please connect to Arduino first.")

# Function to stop waveform generation
def stop_waveform():
    global ser, is_running
    if ser:
        is_running = False
        ser.write(b"STOP\n")
        messagebox.showinfo("Waveform", "Waveform generation stopped!")
        # After stopping, calculate and display overall averages if cycles were detected
        if cycle_stats:
            calculate_and_display_average_cycle_stats()
    else:
        messagebox.showwarning("Warning", "Please connect to Arduino first.")

# Function to read data from Arduino
def read_data():
    global data, all_cycles_data
    current_cycle_data = []
    in_forward_sweep = False
    last_voltage = -float('inf')

    # Get potential_low and potential_high from the selected sweep range
    selected_sweep_range_str = voltage_sweep_combobox.get()
    sweep_values = VOLTAGE_SWEEP_RANGES.get(selected_sweep_range_str)
    
    if sweep_values:
        pot_low = sweep_values["potential_low"]
        pot_high = sweep_values["potential_high"]
    else:
        print("Error: Voltage Sweep Range not selected or invalid. Using defaults for cycle detection.")
        pot_low = 0.0
        pot_high = 1.0

    while ser and ser.is_open and is_running:
        try:
            line = ser.readline().decode().strip()
            if line.startswith("DATA,"):
                parts = line.split(',')
                if len(parts) == 3:
                    try:
                        measured_voltage2 = float(parts[1])
                        current = float(parts[2])
                        data.append((measured_voltage2, current))
                        current_cycle_data.append((measured_voltage2, current))

                        # Cycle detection logic
                        if not in_forward_sweep and measured_voltage2 >= pot_low and measured_voltage2 > last_voltage:
                            in_forward_sweep = True

                        if in_forward_sweep and measured_voltage2 < last_voltage and last_voltage >= pot_high * 0.9:
                            if current_cycle_data:
                                all_cycles_data.append(list(current_cycle_data))
                                process_cycle_data(current_cycle_data)
                                current_cycle_data = []
                            in_forward_sweep = False

                        last_voltage = measured_voltage2

                    except ValueError:
                        print(f"Invalid data received: {line}")
        except Exception as e:
            print(f"Error reading data: {e}")

    # Process remaining data after stopping
    if current_cycle_data:
        all_cycles_data.append(list(current_cycle_data))
        process_cycle_data(current_cycle_data)

# Function to process data for a single cycle
def process_cycle_data(cycle_data):
    global cycle_stats
    if not cycle_data:
        return

    voltages, currents = zip(*cycle_data)
    currents_np = np.array(currents)

    max_current = np.max(currents_np)
    min_current = np.min(currents_np)
    max_current_idx = np.argmax(currents_np)
    min_current_idx = np.argmin(currents_np)
    voltage_at_max_current = voltages[max_current_idx]
    voltage_at_min_current = voltages[min_current_idx]
    ratio = max_current / min_current if min_current != 0 else float('inf')

    cycle_stats.append({
        'max_current': max_current,
        'min_current': min_current,
        'voltage_at_max_current': voltage_at_max_current,
        'voltage_at_min_current': voltage_at_min_current,
        'ratio': ratio
    })
    
    # Update status label
    status_label.config(text=f"Cycle {len(cycle_stats)}: Max I={max_current:.6f}A, Min I={min_current:.6f}A")

# Function to calculate and display average cycle statistics
def calculate_and_display_average_cycle_stats():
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
        f"Average Max Current: {avg_max_current:.6f} A\n"
        f"Average Min Current: {avg_min_current:.6f} A\n"
        f"Average Voltage at Max Current: {avg_voltage_at_max_current:.4f} V\n"
        f"Average Voltage at Min Current: {avg_voltage_at_min_current:.4f} V\n"
        f"Average Max/Min Current Ratio: {avg_ratio:.4f}"
    )
    messagebox.showinfo("Average Cycle Statistics", stats_message)

# Function to update the plot
def update_plot(frame):
    if data:
        # Calculate moving average
        smoothed_data = moving_average(data, window_size)
        measured_voltage2, current = zip(*smoothed_data)
        ax.clear()
        ax.plot(measured_voltage2, current, 'b-', linewidth=2, label='Current vs Measured Voltage')
        ax.set_xlabel('Measured Voltage (V)', fontsize=12)
        ax.set_ylabel('Current (A)', fontsize=12)
        ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
        ax.legend()
        ax.grid(True, alpha=0.3)

        # Calculate and display statistics
        if current:
            current_np = np.array(current)
            max_current_plot = np.max(current_np)
            min_current_plot = np.min(current_np)
            max_current_idx_plot = np.argmax(current_np)
            min_current_idx_plot = np.argmin(current_np)
            voltage_at_max_current_plot = measured_voltage2[max_current_idx_plot]
            voltage_at_min_current_plot = measured_voltage2[min_current_idx_plot]
            ratio_plot = max_current_plot / min_current_plot if min_current_plot != 0 else float('inf')

            # Display statistics on plot
            ax.text(0.02, 0.98, f'Max I: {max_current_plot:.6f} A (at {voltage_at_max_current_plot:.4f} V)',
                    transform=ax.transAxes, verticalalignment='top', 
                    bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=1, alpha=0.8))
            ax.text(0.02, 0.90, f'Min I: {min_current_plot:.6f} A (at {voltage_at_min_current_plot:.4f} V)',
                    transform=ax.transAxes, verticalalignment='top',
                    bbox=dict(boxstyle="round,pad=0.3", fc="yellow", ec="blue", lw=1, alpha=0.8))
    
    if canvas:
        canvas.draw_idle()

# Function to calculate moving average
def moving_average(data, window_size):
    if len(data) < window_size:
        return data
    smoothed = []
    for i in range(len(data)):
        if i < window_size - 1:
            smoothed.append(data[i])
        else:
            window = data[i - window_size + 1:i + 1]
            avg_voltage = sum(x[0] for x in window) / window_size
            avg_current = sum(x[1] for x in window) / window_size
            smoothed.append((avg_voltage, avg_current))
    return smoothed

# Function to save the plot
def save_plot():
    global fig
    if fig:
        try:
            fig.savefig("current_vs_measured_voltage.png", dpi=300, bbox_inches='tight')
            messagebox.showinfo("Save Plot", "Plot saved as 'current_vs_measured_voltage.png'.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save plot: {e}")
    else:
        messagebox.showwarning("Warning", "No plot to save.")

# Function to reset plot data
def reset_plot_data():
    global data, all_cycles_data, cycle_stats
    data = []
    all_cycles_data = []
    cycle_stats = []
    if ax:
        ax.clear()
        ax.set_xlabel('Measured Voltage (V)', fontsize=12)
        ax.set_ylabel('Current (A)', fontsize=12)
        ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
        ax.grid(True, alpha=0.3)
        if canvas:
            canvas.draw_idle()
    status_label.config(text="Ready - Data reset")
    messagebox.showinfo("Reset", "Plot data and cycle statistics reset.")

# Function to save data to CSV
def save_data_to_csv():
    if data:
        try:
            with open('measured_data.csv', 'w', newline='') as csvfile:
                csv_writer = csv.writer(csvfile)
                csv_writer.writerow(['Measured Voltage (V)', 'Current (A)'])
                for row in data:
                    csv_writer.writerow(row)
            messagebox.showinfo("Save Data", "Data saved to 'measured_data.csv'.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save data: {e}")
    else:
        messagebox.showwarning("Warning", "No data to save.")

# Create the main window
root = tk.Tk()
root.title("Arduino Electrochemical Interface")
root.geometry("1400x900")  # Larger window size

# Configure style
style = ttk.Style()
style.configure('TFrame', background='#f0f0f0')
style.configure('TLabel', background='#f0f0f0', font=('Arial', 10))
style.configure('TButton', font=('Arial', 10))
style.configure('TCombobox', font=('Arial', 10))

# Main container
main_container = ttk.Frame(root, padding="20")
main_container.pack(fill=tk.BOTH, expand=True)

# Left panel for controls
left_panel = ttk.LabelFrame(main_container, text="Control Panel", padding="15")
left_panel.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))

# Right panel for plot
right_panel = ttk.LabelFrame(main_container, text="Real-time Plot", padding="15")
right_panel.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

# Connection status
connection_frame = ttk.Frame(left_panel)
connection_frame.pack(fill=tk.X, pady=(0, 15))

ttk.Label(connection_frame, text="Connection Status:", font=('Arial', 11, 'bold')).pack(anchor=tk.W)
connection_status = ttk.Label(connection_frame, text="Disconnected", foreground="red", font=('Arial', 10, 'bold'))
connection_status.pack(anchor=tk.W, pady=(5, 0))

# Input fields
input_frame = ttk.Frame(left_panel)
input_frame.pack(fill=tk.X, pady=(0, 20))

# COM Port
ttk.Label(input_frame, text="COM Port:").grid(row=0, column=0, sticky=tk.W, pady=5)
com_port_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
com_port_entry.grid(row=0, column=1, sticky=tk.W, padx=(10, 0), pady=5)
com_port_entry.insert(0, "COM3")

# Scan Rate
ttk.Label(input_frame, text="Scan Rate (mV/s):").grid(row=1, column=0, sticky=tk.W, pady=5)
scan_rate_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
scan_rate_entry.grid(row=1, column=1, sticky=tk.W, padx=(10, 0), pady=5)
scan_rate_entry.insert(0, "100")

# Voltage Sweep Range
ttk.Label(input_frame, text="Voltage Sweep Range:").grid(row=2, column=0, sticky=tk.W, pady=5)
voltage_sweep_combobox = ttk.Combobox(input_frame, values=list(VOLTAGE_SWEEP_RANGES.keys()), 
                                     width=18, font=('Arial', 10), state="readonly")
voltage_sweep_combobox.grid(row=2, column=1, sticky=tk.W, padx=(10, 0), pady=5)
voltage_sweep_combobox.set("-0.5V to +0.5V")

# Number of Pulses
ttk.Label(input_frame, text="Number of Pulses:").grid(row=3, column=0, sticky=tk.W, pady=5)
num_pulses_entry = ttk.Entry(input_frame, width=20, font=('Arial', 10))
num_pulses_entry.grid(row=3, column=1, sticky=tk.W, padx=(10, 0), pady=5)
num_pulses_entry.insert(0, "5")

# Resistor Gain
ttk.Label(input_frame, text="Resistor Gain:").grid(row=4, column=0, sticky=tk.W, pady=5)
resistor_value_combobox = ttk.Combobox(input_frame, values=list(RESISTOR_GAINS.keys()), 
                                      width=18, font=('Arial', 10), state="readonly")
resistor_value_combobox.grid(row=4, column=1, sticky=tk.W, padx=(10, 0), pady=5)
resistor_value_combobox.set("Gain1 (330Ω)")

# Button frame
button_frame = ttk.Frame(left_panel)
button_frame.pack(fill=tk.X)

# Connection buttons
connect_button = ttk.Button(button_frame, text="Connect", command=lambda: connect_arduino(com_port_entry.get()))
connect_button.pack(fill=tk.X, pady=2)

disconnect_button = ttk.Button(button_frame, text="Disconnect", command=disconnect_arduino)
disconnect_button.pack(fill=tk.X, pady=2)

send_button = ttk.Button(button_frame, text="Send Parameters", command=send_parameters)
send_button.pack(fill=tk.X, pady=2)

# Operation buttons
start_button = ttk.Button(button_frame, text="Start Waveform", command=start_waveform)
start_button.pack(fill=tk.X, pady=2)

stop_button = ttk.Button(button_frame, text="Stop Waveform", command=stop_waveform)
stop_button.pack(fill=tk.X, pady=2)

# Data management buttons
save_button = ttk.Button(button_frame, text="Save Plot", command=save_plot)
save_button.pack(fill=tk.X, pady=2)

reset_button = ttk.Button(button_frame, text="Reset Data", command=reset_plot_data)
reset_button.pack(fill=tk.X, pady=2)

save_csv_button = ttk.Button(button_frame, text="Save Data to CSV", command=save_data_to_csv)
save_csv_button.pack(fill=tk.X, pady=2)

# Status label
status_label = ttk.Label(left_panel, text="Ready - Connect to Arduino to begin", 
                        font=('Arial', 9), foreground="blue")
status_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(15, 0))

# Initialize plot in right panel
fig, ax = plt.subplots(figsize=(10, 8))
ax.set_xlabel('Measured Voltage (V)', fontsize=12)
ax.set_ylabel('Current (A)', fontsize=12)
ax.set_title('Real-Time Current vs Measured Voltage', fontsize=14, fontweight='bold')
ax.grid(True, alpha=0.3)

canvas = FigureCanvasTkAgg(fig, master=right_panel)
canvas_widget = canvas.get_tk_widget()
canvas_widget.pack(fill=tk.BOTH, expand=True)

# Add matplotlib toolbar
toolbar = NavigationToolbar2Tk(canvas, right_panel)
toolbar.update()
canvas_widget.pack(fill=tk.BOTH, expand=True)

# Start animation
ani = FuncAnimation(fig, update_plot, interval=1000, cache_frame_data=False)

# Run the application
root.mainloop()

