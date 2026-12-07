#!/usr/bin/env python3
"""
Minimal reference client for Beca-type electric floor-heating thermostats that use a
USR-WIFI232-S Wi-Fi-serial module with the custom 8-byte protocol.

NOT for Tuya-module Beca thermostats (those use the "55 AA" TuyaMCU protocol; use
WThermostatBeca / the ESPHome Beca component instead).

Frame (both directions), 8 bytes:
    [cmd][0x01][0x01][b3][0xFE][b5][b6][checksum]
    checksum = (sum(bytes[0..6]) & 0xFF) ^ 0xA5

Status reply:  b5 = setpoint*2 (C), b6 = current*2 (C), b3 = status bits.

Transport: the USR module is a transparent bridge, so TCP:8899 == the MCU UART, 1:1.
Caveat: the MCU transmits replies at ~2560 baud while the USR is locked to 2400, so reading
status *through the module* is lossy. Sending commands is reliable. For clean reads, talk to the
MCU directly from an ESP/USB-UART at ~2560 baud (see --serial).

Usage:
    python3 beca_usr.py --tcp 10.10.100.254:8899 status
    python3 beca_usr.py --tcp 10.10.100.254:8899 set-temp 22.5
    python3 beca_usr.py --tcp 10.10.100.254:8899 on
    python3 beca_usr.py --tcp 10.10.100.254:8899 off
    python3 beca_usr.py --serial /dev/ttyUSB0 --baud 2560 status   # direct MCU tap

This file is public-domain-ish reference (MIT, see repo). No warranty.
"""
import argparse, socket, sys, time

XOR = 0xA5

def checksum(b):
    return (sum(b[:7]) & 0xFF) ^ XOR

def frame(cmd, b3=0x18, b4=0xFE, b5=0x2C, b6=0x01):
    f = bytearray([cmd & 0xFF, 0x01, 0x01, b3 & 0xFF, b4 & 0xFF, b5 & 0xFF, b6 & 0xFF, 0x00])
    f[7] = checksum(f)
    return bytes(f)

# --- commands -------------------------------------------------------------
def cmd_status():          return frame(0xA0, b3=0x18, b5=0x2C, b6=0x01)      # A0 01 01 18 FE 2C 01 40
def cmd_set_temp(celsius): return frame(0xA6, b3=0x18, b5=int(round(celsius * 2)), b6=0x01)
def cmd_on():              return frame(0xA1, b3=0x18 | 0x10)                 # switch bit set
def cmd_off():             return frame(0xA1, b3=0x18 & ~0x10)
def cmd_lock(on):          return bytes([0xA4,1,1,1 if on else 0,1,1,1,0x0F if on else 0x0C])

# --- reply decode ---------------------------------------------------------
def decode_status(f):
    if len(f) != 8 or f[7] != checksum(f):
        return None
    b3 = f[3]
    return {
        "raw":       f.hex(" "),
        "setpoint":  f[5] / 2.0,
        "current":   f[6] / 2.0,
        "switch_on": bool(b3 & 0x10),
        "lock":      bool((b3 >> 2) & 1),
        "mode":      (b3 >> 3) & 1,
        "menu":      (b3 & 0x60) >> 5,
        "fan":       b3 & 0x03,
    }

# --- transports -----------------------------------------------------------
class TcpLink:
    def __init__(self, hostport):
        host, port = hostport.rsplit(":", 1)
        self.s = socket.create_connection((host, int(port)), timeout=6)
        self.s.settimeout(2.0)
    def send(self, data): self.s.sendall(data)
    def recv8(self):
        buf = b""
        t = time.time()
        while len(buf) < 8 and time.time() - t < 2.5:
            try:
                d = self.s.recv(64)
                if not d: break
                buf += d
            except socket.timeout:
                break
        return buf[:8]
    def close(self): self.s.close()

class SerialLink:
    """Direct MCU tap. Uses pyserial if available, else raw termios2 custom baud on Linux."""
    def __init__(self, dev, baud):
        self.baud = baud
        try:
            import serial  # pyserial
            self.ser = serial.Serial(dev, baud, timeout=2.0)
            self._raw = None
        except ImportError:
            self.ser = None
            self._raw = _open_termios2(dev, baud)
    def send(self, data):
        if self.ser: self.ser.write(data)
        else:
            import os; os.write(self._raw, data)
    def recv8(self):
        buf = b""; t = time.time()
        if self.ser:
            while len(buf) < 8 and time.time() - t < 2.5:
                buf += self.ser.read(8 - len(buf))
        else:
            import os, select
            while len(buf) < 8 and time.time() - t < 2.5:
                r, _, _ = select.select([self._raw], [], [], 0.2)
                if r:
                    buf += os.read(self._raw, 8 - len(buf))
        return buf[:8]
    def close(self):
        if self.ser: self.ser.close()
        else:
            import os; os.close(self._raw)

def _open_termios2(dev, baud):
    """Set an arbitrary (non-standard) baud rate on Linux via termios2 ioctl."""
    import os, array, fcntl
    TCGETS2, TCSETS2 = 0x802C542A, 0x402C542B
    BOTHER, CBAUD = 0o010000, 0o010017
    CS8, CREAD, CLOCAL = 0o060, 0o200, 0o4000
    fd = os.open(dev, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    buf = array.array('I', [0] * 11)
    fcntl.ioctl(fd, TCGETS2, buf, True)
    buf[0] = buf[1] = buf[3] = 0
    buf[2] = (buf[2] & ~CBAUD) | BOTHER | CS8 | CREAD | CLOCAL
    buf[-2] = buf[-1] = baud
    fcntl.ioctl(fd, TCSETS2, buf, True)
    return fd

# --- cli ------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Beca USR-WIFI232-S thermostat client")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--tcp", metavar="HOST:PORT", help="USR module, e.g. 10.10.100.254:8899")
    g.add_argument("--serial", metavar="DEV", help="direct MCU UART tap, e.g. /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=2560, help="serial baud (MCU TX ~2560)")
    ap.add_argument("action", choices=["status", "set-temp", "on", "off", "lock", "unlock"])
    ap.add_argument("value", nargs="?", help="temperature for set-temp")
    a = ap.parse_args()

    link = TcpLink(a.tcp) if a.tcp else SerialLink(a.serial, a.baud)
    try:
        if a.action == "status":
            # retry: reads are lossy through the USR module
            for _ in range(20):
                link.send(cmd_status())
                st = decode_status(link.recv8())
                if st:
                    print(st); return
                time.sleep(0.3)
            print("no valid status frame (baud mismatch through USR module is expected; "
                  "read directly from the MCU at ~2560 baud)", file=sys.stderr)
            sys.exit(1)
        elif a.action == "set-temp":
            if not a.value: ap.error("set-temp needs a temperature")
            link.send(cmd_set_temp(float(a.value))); print(f"set-temp {a.value} sent")
        elif a.action == "on":    link.send(cmd_on());        print("on sent")
        elif a.action == "off":   link.send(cmd_off());       print("off sent")
        elif a.action == "lock":  link.send(cmd_lock(True));  print("lock sent")
        elif a.action == "unlock":link.send(cmd_lock(False)); print("unlock sent")
    finally:
        link.close()

if __name__ == "__main__":
    main()
