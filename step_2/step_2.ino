#include <Wire.h>
#include <Adafruit_MCP4725.h>

// Create an instance of the MCP4725
Adafruit_MCP4725 dac;

// Configurable parameters (initial values)
float scanRate = 100.0;      // mV/s (default scan rate)
float potentialLow = 0.0;    // Lower potential (V)
float potentialHigh = 5.0;   // Upper potential (V)
int numPulses = 2;           // Number of pulses
float resistorValue = 10000.0;  // Resistor value (Ohms)

// DAC constants
const int maxDACValue = 4095;   // 12-bit resolution

// Variables
bool running = false; // Control the waveform generation

void setup() {
  Serial.begin(9600);
  Wire.begin();
  dac.begin(0x61);

  Serial.println("Arduino ready. Waiting for commands...");
}

void loop() {
  if (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    processCommand(command);
  }

  if (running) {
    generateTriangularWave();
  }
}

void processCommand(String command) {
  command.trim();

  if (command.startsWith("SET")) {
    if (command.startsWith("SET SCAN_RATE")) {
      scanRate = command.substring(13).toFloat();
      Serial.println("Scan rate updated: " + String(scanRate));
    } else if (command.startsWith("SET POT_LOW")) {
      potentialLow = command.substring(12).toFloat();
      Serial.println("Potential low updated: " + String(potentialLow));
    } else if (command.startsWith("SET POT_HIGH")) {
      potentialHigh = command.substring(13).toFloat();
      Serial.println("Potential high updated: " + String(potentialHigh));
    } else if (command.startsWith("SET PULSES")) {
      numPulses = command.substring(11).toInt();
      Serial.println("Number of pulses updated: " + String(numPulses));
    } else if (command.startsWith("SET RESISTOR")) {
      resistorValue = command.substring(13).toFloat();
      Serial.println("Resistor value updated: " + String(resistorValue));
    }
  } else if (command == "START") {
    running = true;
    Serial.println("Waveform generation started.");
  } else if (command == "STOP") {
    running = false;
    Serial.println("Waveform generation stopped.");
  }
}

void generateTriangularWave() {
  // Calculate the total number of steps based on the scan rate and potential range
  int totalSteps = (potentialHigh - potentialLow) * 1000 / scanRate; // Total steps for the potential range at the current scan rate
  float stepSize = (potentialHigh - potentialLow) / totalSteps;

  // Total time for one pulse (calculated based on the scan rate)
  float totalTime = (potentialHigh - potentialLow) / (scanRate / 1000.0); // in seconds
  float timePerStep = totalTime / ( totalSteps); // time for both increasing and decreasing phases

  for (int pulse = 0; pulse < numPulses; pulse++) {
    // Increasing phase
    for (int step = 0; step <= totalSteps; step++) {
      float voltage = potentialLow + step * stepSize;
      dac.setVoltage((int)(voltage / 5.0 * maxDACValue), false);
      measureAndSendData(voltage);
      delay((int)(timePerStep * 1000)); // Convert seconds to milliseconds
    }
    // Decreasing phase
    for (int step = totalSteps; step >= 0; step--) {
      float voltage = potentialLow + step * stepSize;
      dac.setVoltage((int)(voltage / 5.0 * maxDACValue), false);
      measureAndSendData(voltage);
      delay((int)(timePerStep * 1000)); // Convert seconds to milliseconds
    }
  }
  running = false; // Stop after generating the set number of pulses
}

void measureAndSendData(float voltage) {
  int adcValue = analogRead(A0);
  float measuredVoltage = adcValue * (5.0 / 1023.0);
  float measuredVoltage2 = voltage - ((potentialHigh - potentialLow)/2) ;

  int systemVoltageADC = analogRead(A1);
  float systemVoltage = systemVoltageADC * (5.0 / 1023.0);
  float systemVoltage1 = systemVoltage - 2.5;
  float current = systemVoltage1 / resistorValue;

  // Send data to Python
  Serial.print("A0,");
  Serial.print(measuredVoltage2, 3);
  Serial.print("A1,");
  Serial.print(systemVoltage, 3);
  Serial.print(",");
  Serial.println(current, 6);
}
