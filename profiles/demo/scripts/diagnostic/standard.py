"""Fault memory before, during and after the run. Compares sent signals with what the ECU reads back."""
from ecu_loop.emulator import every


def start(diag):
    diag.faults()


@every(50)
def compare(diag):
    diag.compare()


@every(3000)
def faults(diag):
    diag.faults()


def finish(diag):
    diag.faults()
