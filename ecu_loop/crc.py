"""CRC-8 with an additional byte per rolling counter value, as published for VAG end-to-end protection."""


def crc8(data, poly=0x2F, init=0xFF, xorout=0xFF):
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ poly) & 0xFF if crc & 0x80 else crc << 1 & 0xFF
    return crc ^ xorout


def counter_crc(table):
    """For `net.send(..., crc=counter_crc(table))`: byte 0 is the CRC, the low nibble of byte 1 the counter."""
    if len(table) != 16:
        raise ValueError("One constant per counter value, so 16 in total")
    return lambda frame: crc8(frame[1:] + bytes([table[frame[1] & 0x0F]]))
