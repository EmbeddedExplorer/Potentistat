#!/usr/bin/env python3
import serial
import serial.tools.list_ports
import time
import csv
import sys
import matplotlib.pyplot as plt
from datetime import datetime

# ===========================
#   Potentiostat Controller
#   For Raspberry Pi (CLI)
# ===========================

baudrate = 9600
csv_filename = f"potentiostat_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
ser = None


# ---------------------------
# Auto detect Arduino port
# ---------------------------
def find_arduino_port():
    ports = serial.tools.list_ports.comports()
    for port in ports:
        if "Arduino" in port.description or "USB Serial" in port.description:
            return port.device
    return None


# ---------------------------
# Connect to Arduino
# ---------------------------
def connect_arduino():
    global ser
    port = find_arduino_port()
    if not port:
        print("❌ No Arduino found. Please check the USB connection.")
        return False

    try:
        ser = serial.Serial(port, baudrate, timeout=1)
        time.sleep(2)
        print(f"✅ Connected to Arduino on {port}")
        greeting = ser.readline().decode().strip()
        if greeting:
            print("Arduino says:", greeting)
        return True
    except Exception as e:
        print("❌ Connection failed:", e)
        return False


# ---------------------------
# Send command
# ---------------------------
def send_cmd(cmd):
    global ser
    if ser is None:
        print("⚠️ Not connected to Arduino.")
        return
    ser.write((cmd + "\n").encode())
    print("→ Sent:", cmd)
    time.sleep(0.2)


# ---------------------------
# Disconnect
# ---------------------------
def disconnect_arduino():
    global ser
    if ser:
        ser.close()
        ser = None
        print("🔌 Disconnected from Arduino.")


# ---------------------------
# Run experiment
# ---------------------------
def run_waveform():
    global ser
    if ser is None:
        print("⚠️ Connect to Arduino first.")
        return

    # Prepare CSV file
    with open(csv_filename, mode="w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Timestamp", "Voltage (V)", "Current (A)"])

        # Prepare live plot
        plt.ion()
        fig, ax = plt.subplots()
        voltages, currents = [], []
        line, = ax.plot([], [], 'b-')
        ax.set_xlabel("Voltage (V)")
        ax.set_ylabel("Current (A)")
        ax.set_title("Live Potentiostat Data")
        ax.grid(True)

        send_cmd("START")

        print("▶️ Waveform started — reading data...")
        try:
            while True:
                line_in = ser.readline().decode(errors="ignore").strip()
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
                        plt.pause(0.001)

                    except ValueError:
                        print("⚠️ Bad data:", line_in)

                elif "stopped" in line_in.lower():
                    print("🟢 Arduino finished waveform.")
                    break

        except KeyboardInterrupt:
            send_cmd("STOP")
            print("\n🛑 Stopped manually by user.")

        plt.ioff()
        plt.show()

    print(f"💾 Data saved to {csv_filename}")


# ---------------------------
# Main menu
# ---------------------------
def main_menu():
    while True:
        print("\n========== Potentiostat Menu ==========")
        print("1. Connect to Arduino")
        print("2. Send parameters")
        print("3. Start waveform")
        print("4. Stop waveform")
        print("5. Disconnect")
        print("6. Exit")
        print("=======================================")

        choice = input("Select option: ").strip()

        if choice == "1":
            connect_arduino()

        elif choice == "2":
            if ser is None:
                print("⚠️ Connect first.")
                continue

            # user inputs
            scan_rate = input("Enter scan rate (mV/s): ") or "100.0"
            pot_low = input("Enter lower potential (V): ") or "0.0"
            pot_high = input("Enter upper potential (V): ") or "5.0"
            pulses = input("Enter number of pulses: ") or "2"
            resistor = input("Enter resistor value (Ohms): ") or "10000"

            send_cmd(f"SET SCAN_RATE {scan_rate}")
            send_cmd(f"SET POT_LOW {pot_low}")
            send_cmd(f"SET POT_HIGH {pot_high}")
            send_cmd(f"SET PULSES {pulses}")
            send_cmd(f"SET RESISTOR {resistor}")

            print("✅ Parameters sent to Arduino.")

        elif choice == "3":
            run_waveform()

        elif choice == "4":
            send_cmd("STOP")
            print("🛑 Sent STOP command.")

        elif choice == "5":
            disconnect_arduino()

        elif choice == "6":
            disconnect_arduino()
            print("👋 Exiting program.")
            sys.exit(0)

        else:
            print("Invalid choice. Try again.")


# ---------------------------
# Run program
# ---------------------------
if __name__ == "__main__":
    print("=== Raspberry Pi Potentiostat Controller ===")
    print("Ensure Arduino Nano is connected via USB.\n")
    main_menu()
