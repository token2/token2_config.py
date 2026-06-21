# Token2 Single-Profile Programmable TOTP Token Configurator

A small command-line tool to set the **seed** and **configuration** of the
Token2 2nd-generation single-profile programmable TOTP token.

This is a single-file open-source reference implementation. It talks ISO 7816
APDUs to the token over either an NFC reader (via
[nfcpy](https://github.com/nfcpy/nfcpy)) or any PC/SC reader (via
[pyscard](https://github.com/LudovicRousseau/pyscard) — contactless or contact).

## Supported tokens

Identified by serial-number prefix:

| Model | Serial prefix |
|---|---|
| OTPC-P1-i | `8659612` |
| OTPC-P2-i | `8659622` |
| OTPC-P2-i-NB | `8659621` |
| miniOTP-2-i | `8659600` |
| miniOTP-3-i | `8659601` |
| miniOTP-3-i-NB | `8659609` |
| C301-i | `8659610` |
| C302-i | `8659632` |

If the token's serial does not match a known prefix, the tool reads its info but
**refuses to program it**, to avoid writing to an unexpected device.

## Readers

Two transports are supported and auto-detected (PC/SC is tried first):

- **PC/SC** (`pyscard`) — any contactless or contact smart-card reader the OS
  exposes through PC/SC. On Windows this is the built-in Smart Card service; on
  Linux it is `pcscd`.
- **nfcpy** — PN533-based USB NFC readers (addressed as `usb:04cc:2533`).

Force a backend with `--transport pcsc` or `--transport nfcpy`. When several
PC/SC readers are connected, pick one with `--reader <name-substring>`.

## Installation

Using a Python virtual environment:

1. Create an environment: `python3 -m venv venv`
   (or `python -m venv venv` depending on your Python executable name)
2. Activate it:
   - Linux/macOS: `source venv/bin/activate`
   - Windows: `venv\Scripts\activate.bat`
3. Install the requirements: `pip install -r requirements.txt`

`requirements.txt`:

```
packaging
sm4
pyscard
nfcpy>=1.0.4
```

`pyscard` is needed for PC/SC readers and `nfcpy` for PN533 NFC readers. You can
install only the one you use; the tool degrades to whichever backend is present.

On Linux, PC/SC also needs the `pcscd` daemon and the PC/SC development headers
(e.g. `sudo apt install pcscd libpcsclite-dev`).

## Usage

```
python token2_config.py -h
```

Set a new seed and configuration with the current host time (`--time 0`), a
30-second TOTP step (`--step 1`), SHA1 (`--algo 1`) and a 30-second display
sleep timeout (`--sleep 2`):

```
python token2_config.py --seed JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP --time 0 --step 1 --algo 1 --sleep 2
```

Set a seed provided in hex:

```
python token2_config.py --seed 48656c6c6f21deadbeef48656c6c6f21deadbeef --hex true
```

Read token info only (no seed/config arguments): run the tool with no write
arguments and it prints the model, serial, and on-device UTC time.

Force the PC/SC backend and select a reader by name:

```
python token2_config.py --transport pcsc --reader "ACS" --seed JBSWY3DPEHPK3PXP --time 0 --step 1 --algo 1 --sleep 2
```

### Arguments

| Argument | Meaning |
|---|---|
| `-s`, `--seed` | Seed in Base32 (max. 32 characters), or hex with `--hex true` |
| `--hex` | If set, `--seed` is treated as a hex string (no Base32 conversion) |
| `-t`, `--time` | UNIX timestamp; use `0` for the current host time |
| `-e`, `--step` | OTP time step: `1`=30s, `2`=60s |
| `-a`, `--algo` | OTP algorithm: `1`=SHA1, `2`=SHA256 |
| `-p`, `--sleep` | Screen sleep timeout: `1`=15s, `2`=30s, `3`=60s, `4`=120s |
| `--transport` | Reader backend: `auto` (default), `pcsc`, or `nfcpy` |
| `--reader` | PC/SC reader name substring (when several are connected) |
| `-l`, `--log` | Logging level: DEBUG, INFO, WARNING, ERROR, CRITICAL |

Notes:

- Setting a new configuration clears the seed on tokens with restricted time
  sync; tokens with unrestricted sync keep it.
- When changing any configuration option, **all** configuration arguments must
  be provided together.

## GUI

A small graphical front-end is provided in `gui.py`. It is a thin wrapper that
shells out to `token2_config.py`, with fields for the seed (plus a **Random**
generator and an optional **QR from Screen** reader) and dropdowns for time
step, algorithm, and sleep timeout.

```
python gui.py
```

The "QR from Screen" button reads an `otpauth://` QR code shown anywhere on your
screen and fills the form from it. It needs two extra packages:

```
pip install pyzbar Pillow
```

(on Linux, also `pyscreenshot` instead of Pillow's grab, and the `zbar` shared
library — e.g. `sudo apt install libzbar0`). Without them the GUI still runs and
burns seeds; only the QR button is disabled.

## Protocol

The wire protocol is documented in [`PROTOCOL.md`](PROTOCOL.md).

## License

Open source. See the repository for license terms.
