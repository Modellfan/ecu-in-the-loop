"""Asks you to switch the ECU on, then for its current consumption. Reads the fault memory afterwards."""
from ecu_loop.emulator import every

DURATION = 20


@every(200)
def steps(diag):
    if diag.state.get("done"):
        return
    diag.state["done"] = True
    if not diag.confirm("Switch the ECU off, wait a moment and switch it on again."):
        return
    diag.ask("How much current does the ECU draw?", unit="mA")
    diag.faults()


def finish(diag):
    diag.faults()
