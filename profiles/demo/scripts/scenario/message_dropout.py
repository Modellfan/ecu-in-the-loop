"""Switches the powertrain message off for a while, to see how the ECU reacts."""
from ecu_loop.emulator import every

DURATION = 10


@every(100)
def dropout(net):
    net.sending("Drive", not 3 <= net.t < 7)
