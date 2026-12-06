# SOP-106 SCADA Sensor Data Quality

Riverbend Water (fictional) | Revision 1 | Effective 2025-01-20 | Owner: Instrumentation and Controls

## 1. Flatline readings

The same reading for 2 hours or more (8 consecutive 15-minute samples) indicates a stuck transmitter or a frozen RTU, not a real process change.

## 2. Confirm with related sensors

Compare the flatlined sensor with the related sensors at the same asset. If the related sensors look normal, classify the alarm as a sensor fault.

## 3. Response

Open an instrumentation work order at priority 4 to calibrate or replace the transmitter. Do not dispatch an operations crew for a sensor fault.

## 4. Units and clocks

South SCADA reports pressure in kPa; convert with 1 psi = 6.895 kPa. South SCADA timestamps are local time without an offset; North SCADA timestamps are UTC.
