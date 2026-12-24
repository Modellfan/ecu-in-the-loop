"""Motor speed up and back down, vehicle speed follows."""
from ecu_loop.emulator import every

DURATION = 12


@every(10)
def powertrain(net):
    net.state["rpm"] = net.ramp((0, 0), (5, 6000), (7, 6000), (11, 0))
    net.send("Drive", Drive_BZ=net.counter("Drive"), MotorSpeed=net.state["rpm"])


@every(100)
def motion(net):
    net.send("Motion", Speed=net.state["rpm"] / 50)


@every(1000)
def mode(net):
    net.send("Mode", DriveMode=net.step((0, 0), (6, 1)))
