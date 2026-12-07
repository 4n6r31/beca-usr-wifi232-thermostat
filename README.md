# Beca thermostat with USR‑WIFI232‑S module — serial protocol

Reverse‑engineered UART/TCP protocol for **Beca‑type electric floor‑heating wall thermostats
that use a USR‑WIFI232‑S Wi‑Fi‑serial module** (not the Tuya module).

If your Beca / Floureon / Beok thermostat has the common **Tuya** Wi‑Fi module, you do **not**
need this — use [WThermostatBeca](https://github.com/fashberg/WThermostatBeca) or the
[ESPHome Beca](https://devices.esphome.io/devices/beca-thermostat/) component, which speak the
Tuya "55 AA" MCU protocol. This repo is for the **other** hardware variant, whose WiFi module
is a generic **USR‑WIFI232‑S** transparent TCP↔UART bridge and whose MCU speaks a **custom
8‑byte protocol** that none of the existing projects cover. These units were sold with a now
dead cloud app ("Beca – Take your modern life") and are effectively bricked for smart use —
until now.

> Status: protocol fully decoded and confirmed on live hardware. Contributed back to the
> community because the stock app is dead and these thermostats are otherwise e‑waste.

---

## TL;DR

- **8‑byte frames**, both directions: `[cmd][0x01][0x01][b3][0xFE][b5][b6][checksum]`
- **Checksum** = `(sum of bytes[0..6] & 0xFF) XOR 0xA5`
- **Read status** → send `A0 01 01 18 FE 2C 01 40`
- **Status reply** (8 bytes): `b5 = setpoint×2 °C`, `b6 = current temp×2 °C`, `b3 = status bits`
- **Baud gotcha (important):** the MCU *receives* at 2400 8N1 but *transmits* at **≈2560 baud**
  (its internal RC oscillator runs ~6–7 % fast). The USR module is locked to standard rates
  (2400) and silently mis‑frames the MCU's replies — which is exactly why the stock Wi‑Fi/cloud
  was always unreliable. **To read replies cleanly, sample at ~2560 baud.** An ESP can; the USR
  module cannot (it rejects non‑standard rates with `+ERR=-4`).

---

## The hardware

- Wall thermostat for **electric under‑tile heating**, external **NTC 10K B3950** floor probe.
- Main board silk‑screen **"WifiBoard v1.3"**. Low‑voltage logic board (mains relay is on a
  separate board).
- **U4** – main MCU, large QFP (the brain; drives the display over ribbon **J2**).
- **USR‑WIFI232‑S** Wi‑Fi‑serial module, SMD‑soldered (shielded can, chip antenna + u.FL).
- **J1** edge header – `VCC / GND / RES` through to the board (handy for GND + tapping UART).
- UART runs between **U4** and the USR module.

### USR module UART pads (top row of the module, pin 1 at the antenna/right side)

| Module pin | Function      | Direction        | Tap for…                         |
|-----------:|---------------|------------------|----------------------------------|
| 5          | UART0_TX      | module → MCU     | inject commands (MCU RX)         |
| 6          | UART0_RX      | MCU → module     | listen to MCU replies (MCU TX)   |
| 15         | +3V3          | power            |                                  |
| 16         | GND           | power            |                                  |

USR factory config (read over its UDP config port): `AT+UART = 2400,8,1,None,NFC`,
`AT+WMODE = AP`, `AT+NETP = TCP,Server,8899`. In AP mode it serves SSID `USR‑WIFI232‑S`
(open), the module is `10.10.100.254`, TCP data port **8899**, UDP config port **48899**.
Being a *transparent* bridge, **bytes over TCP:8899 == bytes on the UART, 1:1.**

To enter UDP config mode: send `HF-A11ASSISTHREAD` to `10.10.100.254:48899`, then `+ok`, then
`AT+...\r` commands.

---

## The protocol

All frames are **exactly 8 bytes**:

```
byte: 0     1     2     3     4     5     6     7
      cmd   0x01  0x01  b3    0xFE  b5    b6    checksum
            (ID0) (ID1)
```

**Checksum** (same in both directions):

```
checksum = (sum(bytes[0..6]) & 0xFF) ^ 0xA5        # 0xA5 = 165
```

The stock app validates every incoming frame against this checksum and **silently drops bad
ones** — a direct tell that the designers knew the link was lossy (see baud note).

### Command bytes

| Name            | cmd   | Notes                                                           |
|-----------------|-------|-----------------------------------------------------------------|
| Get status      | `0xA0`| `A0 01 01 18 FE 2C 01 40`                                        |
| Switch / mode   | `0xA1`| flags packed into **b3** (see below)                            |
| Set temperature | `0xA6`| **b5 = round(setpoint × 2)**, b3=`0x18`, b4=`0xFE`, b6=`0x01`    |
| Lock            | `0xA4`| on: `A4 01 01 01 01 01 01 0F` · off: `A4 01 01 00 01 01 01 0C`   |
| Set clock       | `0xA8`| b3=sec, b4=min, b5=hour, b6=weekday(1–7)                         |

**b3 status/flag bits** (used by `0xA1` to set, and by the reply to report):

| Bit(s)       | Meaning                                  |
|--------------|------------------------------------------|
| `b3 & 0x10`  | switch **ON** (0 = off)                  |
| `(b3>>2)&1`  | child **lock** on                        |
| `b3 & 0x08`  | mode (0/1)                               |
| `b3 & 0x60`  | menu (0 / 0x20=1 / 0x40=2)               |
| `b3 & 0x03`  | fan/"wind" (0 auto, 3 low, 2 mid, 1 high)|

### Status reply (MCU → host)

8 bytes, same checksum. `b0` of the reply is `0x50` (not an echo of `0xA0`).

| Field    | Decode             |
|----------|--------------------|
| setpoint | `b5 / 2` °C        |
| current  | `b6 / 2` °C        |
| status   | `b3` bits as above |

**Confirmed capture** (on the bench, floor probe disconnected):

```
50 01 01 38 FE 14 FC 3D
                 │  │  └ checksum OK: (0x50+01+01+0x38+0xFE+0x14+0xFC)&0xFF ^ 0xA5 = 0x3D
                 │  └ b6 = 0xFC = 252 → 126.0 °C  (open‑circuit NTC = max reading)
                 └ b5 = 0x14 = 20  →  10.0 °C setpoint
b3 = 0x38 → switch ON (0x10), mode=1 (0x08), menu=1 (0x20), lock off
```

---

## The baud quirk (why your thermostat never worked on Wi‑Fi)

Measured on live hardware:

- The MCU **receives** commands fine at **2400 8N1** (it parses and answers every valid query).
- The MCU **transmits** its replies at **≈2560 baud** — ~6–7 % faster than 2400. This is the
  signature of an internal **RC oscillator** (or a baud‑divisor that doesn't land on 2400), a
  fixed factory characteristic, *not* a failing crystal and *not* something that degrades.
- The USR module is fixed at **2400** and refuses non‑standard rates (`AT+UART=2560` → `+ERR=-4`).
  At 2400 it mis‑frames the MCU's ~2560 replies and drops them, so the module forwards **almost
  no status** back over TCP. Commands you *send* get through; status you try to *read* mostly
  doesn't. That's the chronic flakiness these units are known for.

**Consequence:** to read replies reliably you must sample at ~2560 (we found a clean, checksum‑
valid plateau at read‑baud **2460–2700, centred ~2560**). A microcontroller with a flexible UART
(ESP8266/ESP32, or a USB‑UART with custom baud via `termios2`) does this easily.

---

## How to actually use it

### Route A — no hardware change, **send‑only** (partial)
Reconfigure the USR module to join your Wi‑Fi (`AT+WMODE=STA`, SSID/key) and talk TCP:8899 with
this protocol. You can **send** commands (set temp, on/off) reliably, but **reading status is
unreliable** because the USR can't match the MCU's ~2560 baud. Good enough for fire‑and‑forget,
not for a proper climate entity.

### Route B — replace the USR with an ESP (recommended for full control)
Desolder / disconnect the USR module, wire an **ESP8266/ESP32** to the UART pads
(ESP‑RX ↔ pin 6 = MCU TX, ESP‑TX ↔ pin 5 = MCU RX, +3V3, GND), and run firmware that speaks this
protocol at **~2560 baud**, exposing a Home Assistant climate entity (ESPHome custom UART
component, or ESP‑IDF). The ESP can match the odd baud → clean, bidirectional. Note the on‑board
3.3 V LDO may not supply an ESP's radio current spikes — consider a separate 3.3 V supply.

### Route C — just replace the thermostat (easiest, no protocol)
If you don't care about keeping the Beca unit, swap it for a natively‑supported Zigbee/Wi‑Fi floor
thermostat (e.g. **Moes ZHT‑SR**, supported in Zigbee2MQTT) and **reuse the existing NTC 10K B3950
floor probe** — same sensor type, so no recalibration needed. A mains‑powered Zigbee thermostat
also acts as a Zigbee router/repeater.

---

## Reference code

[`beca_usr.py`](beca_usr.py) — a minimal, dependency‑free Python reference: builds/validates
frames, reads status over TCP (or serial), sends set‑temp / on‑off. Point it at your module's IP
or a serial device.

---

## How this was decoded

- Static analysis of the stock Android app (`com.usr.thermostat`): classes `Order`, `Operations`
  (checksum), `State` (reply decode), `SocketInputThread` (framing/validation). These gave the
  frame layout, command bytes, checksum, and reply decode.
- Live confirmation on the hardware: USR module config read over UDP:48899; command injection over
  TCP:8899; MCU replies captured on a USB‑UART tap at a swept custom baud, validated by the
  protocol's own checksum (clean frames only at ~2460–2700 baud → the ~2560 finding).

## License

MIT — see [LICENSE](LICENSE). Protocol facts are interoperability information; share freely.

*Reverse‑engineered for personal interoperability, with the help of Claude (Anthropic). No
affiliation with Beca or USR IoT. Work out the baud for your own unit — RC oscillators vary a few
percent part to part.*
