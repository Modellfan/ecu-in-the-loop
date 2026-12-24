"""Clears the fault memory first, so that every trouble code belongs to this run."""
from ecu_loop.emulator import every

WRITES = ["14FFFFFF"]  # the human confirms this before the run


def start(diag):
    diag.request("14FFFFFF")
    diag.faults()


@every(1000)
def faults(diag):
    diag.faults()


def finish(diag):
    diag.faults()
