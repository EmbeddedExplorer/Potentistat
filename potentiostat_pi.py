import serial
import time
import csv
import matplotlib.pyplot as plt
from datetime import datetime

# ---- User settings ----
port = "COM13"   # Change to your port (check with 'ls /dev/tty*')
baudrate = 9600
csv_filename = "potentiostat_data.csv"

# ---- Parameters to send ----
scan_rate = 100.0
pot_low = 0.0
pot_high = 5.0
pulses = 2
resistor = 10000

# ---- Initialize serial ----
ser = serial.Serial(port, baudrate, timeout=1)
time.sleep(2)  # wait for Arduino reset

print(ser.readline().decode().strip())  # print greeting line from Arduino

# ---- Configure Arduino ----
def send_cmd(cmd):
    ser.write((cmd + "\n").encode())
    print("Sent:", cmd)
    time.sleep(0.2)

send_cmd(f"SET SCAN_RATE {scan_rate}")
send_cmd(f"SET POT_LOW {pot_low}")
send_cmd(f"SET POT_HIGH {pot_high}")
send_cmd(f"SET PULSES {pulses}")
send_cmd(f"SET RESISTOR {resistor}")
time.sleep(0.5)

# ---- Start experiment ----
send_cmd("START")

# Prepare CSV file
with open(csv_filename, mode="w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["Timestamp", "Voltage (V)", "Current (A)"])

    plt.ion()
    fig, ax = plt.subplots()
    voltages, currents = [], []
    line, = ax.plot([], [], 'b-')
    ax.set_xlabel("Voltage (V)")
    ax.set_ylabel("Current (A)")
    ax.set_title("Live Potentiostat Data")

    try:
        while True:
            line_in = ser.readline().decode().strip()
            if not line_in:
                continue

            if line_in.startswith("DATA"):
                try:
                    _, v_str, i_str = line_in.split(',')
                    voltage = float(v_str)
                    current = float(i_str)
                    timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                    writer.writerow([timestamp, voltage, current])

                    voltages.append(voltage)
                    currents.append(current)

                    # live update
                    line.set_xdata(voltages)
                    line.set_ydata(currents)
                    ax.relim()
                    ax.autoscale_view()
                    plt.pause(0.01)
                except ValueError:
                    print("Bad data:", line_in)

            elif "stopped" in line_in.lower():
                print("Arduino finished.")
                break

    except KeyboardInterrupt:
        send_cmd("STOP")
        print("Stopped manually.")

print("Data saved to", csv_filename)
ser.close()
