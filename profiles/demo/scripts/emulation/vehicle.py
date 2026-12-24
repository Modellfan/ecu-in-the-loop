"""Keeps the messages of the vehicle alive at standstill until stopped."""
from ecu_loop.emulator import every

DURATION = float("inf")


@every(10)
def powertrain(net):
    net.send("Drive", Drive_BZ=net.counter("Drive"), MotorSpeed=0)


@every(100)
def motion(net):
    net.send("Motion", Speed=0)


@every(1000)
def mode(net):
    net.send("Mode", DriveMode=0)
