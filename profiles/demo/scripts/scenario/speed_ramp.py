"""Motor speed up and back down, vehicle speed follows, mode changes at half time."""
from ecu_loop.emulator import every

DURATION = 12


@every(10)
def drive(net):
    rpm = net.ramp((0, 0), (5, 6000), (7, 6000), (11, 0))
    net.set("Drive.MotorSpeed", rpm)
    net.set("Motion.Speed", rpm / 50)
    net.set("Mode.DriveMode", net.step((0, 0), (6, 1)))
