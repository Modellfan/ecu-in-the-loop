"""Checksums from the profile reach every emulation script."""
import types

import cantools

from ecu_loop.crc import crc8, tables
from ecu_loop.emulator import Net

DBC = """VERSION ""
BU_: V
BO_ 168 M: 8 V
 SG_ M_CRC : 0|8@1+ (1,0) [0|255] "" V
 SG_ M_BZ : 8|4@1+ (1,0) [0|15] "" V
 SG_ X : 16|16@1+ (1,0) [0|65535] "" V
"""
TABLE = bytes(range(16, 32))


def net(crc):
    sent = []
    n = Net(types.SimpleNamespace(session=None, send=lambda who, i, data, **k: sent.append(bytes(data))), cantools.database.load_string(DBC, "dbc"), 1, "t")
    n.crc = tables({"crc": crc})
    return n, sent


def test_checksum_follows_counter_and_changed_values():
    n, sent = net({"M": TABLE.hex()})
    for i in range(20):
        if i == 10:
            n.override("M.X", 1234)
        n.send("M", M_BZ=n.counter("M"), X=i)
    assert [f[1] & 15 for f in sent] == [i % 16 for i in range(20)]
    assert all(f[0] == crc8(f[1:] + bytes([TABLE[f[1] & 15]])) for f in sent)
    assert int.from_bytes(sent[-1][2:4], "little") == 1234


def test_a_script_can_replace_or_drop_the_checksum():
    n, sent = net({"M": TABLE.hex()})
    n.send("M", crc=lambda f: 7)
    n.send("M", crc=False)
    assert [f[0] for f in sent] == [7, 0]


def test_without_a_table_byte_0_is_untouched():
    n, sent = net({})
    n.send("M", M_CRC=9)
    assert sent[0][0] == 9
