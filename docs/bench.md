# First contact on the test bench

Click the connection symbol in the header, choose the interface, then press *Run* (▶, also in the header) with the emulation `silent` and the diagnostic script `identify`. Nothing is written to the ECU.

## Before you connect

1. The ECU is on an isolated bench, not in a vehicle.
2. Supply from a bench power supply with a current limit. Pin assignment and supply voltage come from the documentation of your ECU, not from this tool.
3. Common ground between ECU, power supply and CANable.
4. CAN high to CAN high, CAN low to CAN low. With the supply off, measure 60 ohm between them: 120 ohm at each end. With 120 ohm one resistor is missing.
5. The bit rate of the profile fits the bus.

## Steps

| Step | What is sent | What you learn |
|---|---|---|
| 1. Connect | No frame | The adapter works |
| 2. Listen | No frame | What the ECU sends on its own, with cycle times |
| 3. Identify and read faults | 0x22 for identifiers, 0x19 02 for trouble codes | CAN IDs, variant, format of trouble codes |

Results from real hardware are logged under *Project, Findings* with the log as source. Results of the virtual ECU are not.

## If nothing arrives while listening

That is not yet a fault. Many ECUs stay silent until they get messages. And a CAN frame is only complete when another node acknowledges it: an ECU alone
with a silent listener repeats its first frame without success. Step 3 opens the adapter in normal mode, so frames can appear only then.

## If the ECU does not answer

The app sends one request and stops. It does not try other CAN IDs. Check supply, wiring and termination first, then the request ID in the profile.

## CANable and listening

The app asks a CANable for silent mode. The published firmware of the first CANable (`canable-fw`, read 2026-12) accepts the command but opens in normal mode
anyway. It then acknowledges the frames of others. On the bench this helps. Do not rely on it as a passive tap on a bus that is in use.
