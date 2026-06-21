#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Token2 single-profile programmable TOTP token configurator.
#
# A single-file command-line tool to set the seed and configuration of the
# Token2 2nd-generation single-profile programmable TOTP token. It speaks
# ISO 7816 APDUs to the token over either:
#
#   * an NFC reader via nfcpy (PN533-based USB readers), or
#   * any PC/SC reader via pyscard (contactless or contact).
#
# The transport is auto-detected; PC/SC is tried first (it covers the widest set
# of readers), then the nfcpy PN533 path. Use --transport to force one.
#
# Open-source reference implementation.

import sys
import base64
import logging
import argparse
from time import time
from datetime import datetime, timezone
from binascii import hexlify, unhexlify

from packaging import version
from sm4 import SM4Key


# ---------------------------------------------------------------------------
# Device key
# ---------------------------------------------------------------------------
# The 16-byte SM4 key this token family authenticates and encrypts with.
DEVICE_SM4_KEY = unhexlify("8AD206883CA369482AB27182B6E83224")


# ---------------------------------------------------------------------------
# Model identification
# ---------------------------------------------------------------------------
# The printed serial begins with a product-specific digit prefix. Matched
# longest-prefix-first so a 6-digit prefix never shadows a 7-digit one.
MODELS = [
    ("8659612", "OTPC-P1-i"),
    ("8659622", "OTPC-P2-i"),
    ("8659621", "OTPC-P2-i-NB"),
    ("8659600", "miniOTP-2-i"),
    ("8659601", "miniOTP-3-i"),
    ("8659609", "miniOTP-3-i-NB"),
    ("8659610", "C301-i"),
    ("8659632", "C302-i"),
]


def model_for_serial(serial):
    """Return the model name for a serial, or None if the prefix is unknown."""
    s = (serial or "").strip()
    best = None
    for prefix, name in MODELS:
        if s.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, name)
    return best[1] if best else None


log = logging.getLogger("token2_prog")


# ---------------------------------------------------------------------------
# Transports
# ---------------------------------------------------------------------------
class TransportError(Exception):
    """Raised when an APDU exchange fails at the transport layer."""


class Transport:
    """
    Common interface: send one APDU and return its response.

    transmit() returns the response data bytes. If expect_data is True the
    status word must be 9000 (else TransportError is raised) and only the data
    is returned. If expect_data is False the 2-byte status word is appended to
    the returned bytes, matching the original tool's check_status=False path.
    """

    def transmit(self, cla, ins, p1, p2, data, expect_data=True):
        raise NotImplementedError

    def close(self):
        pass


class PcscTransport(Transport):
    """PC/SC transport via pyscard. Works with contactless and contact readers."""

    def __init__(self, reader_substr=None):
        from smartcard.System import readers as list_readers
        from smartcard.Exceptions import NoCardException, CardConnectionException

        self._NoCard = NoCardException
        self._ConnErr = CardConnectionException

        try:
            all_readers = list_readers()
        except Exception as exc:
            # No PC/SC service running, no context, etc. Surface cleanly so the
            # caller can fall through to another transport or report "no reader".
            raise TransportError("PC/SC unavailable (%s)" % exc)
        if not all_readers:
            raise TransportError("no PC/SC readers found.")
        chosen = None
        if reader_substr:
            needle = reader_substr.lower()
            matches = [r for r in all_readers if needle in str(r).lower()]
            if len(matches) == 1:
                chosen = matches[0]
            elif not matches:
                raise TransportError(
                    "no PC/SC reader matches '%s'. Connected: %s"
                    % (reader_substr, "; ".join(str(r) for r in all_readers)))
            else:
                raise TransportError(
                    "'%s' matches several readers; be more specific: %s"
                    % (reader_substr, "; ".join(str(r) for r in matches)))
        elif len(all_readers) == 1:
            chosen = all_readers[0]
        else:
            raise TransportError(
                "several PC/SC readers connected; pass --reader <substring>: %s"
                % "; ".join(str(r) for r in all_readers))

        self.reader = chosen
        self.conn = chosen.createConnection()
        try:
            self.conn.connect()
        except (self._NoCard, self._ConnErr) as exc:
            raise TransportError("could not connect to the card: %s" % exc)
        log.info("Using PC/SC reader: %s", chosen)

    def transmit(self, cla, ins, p1, p2, data, expect_data=True):
        apdu = [cla, ins, p1, p2, len(data)] + list(data)
        try:
            resp, sw1, sw2 = self.conn.transmit(apdu)
        except (self._NoCard, self._ConnErr) as exc:
            raise TransportError("APDU transmit failed: %s" % exc)
        if expect_data:
            if (sw1, sw2) != (0x90, 0x00):
                raise TransportError("status %02X%02X" % (sw1, sw2))
            return bytes(resp)
        # check_status=False semantics: return data + SW so the caller can
        # inspect 9000 / 6983 itself.
        return bytes(resp) + bytes([sw1, sw2])

    def close(self):
        try:
            self.conn.disconnect()
        except Exception:
            pass


class NfcpyTransport(Transport):
    """nfcpy transport for PN533-based USB NFC readers."""

    def __init__(self):
        from nfc.clf import ContactlessFrontend
        from nfc.tag.tt4 import Type4TagCommandError

        self._CmdError = Type4TagCommandError
        try:
            self.clf = ContactlessFrontend("usb:04cc:2533")
        except IOError:
            raise TransportError("no PN533 NFC reader found.")
        self.tag = self.clf.connect(rdwr={"on-connect": lambda tag: False})
        if self.tag is None:
            raise TransportError("no tag presented on the NFC reader.")

    def transmit(self, cla, ins, p1, p2, data, expect_data=True):
        try:
            resp = self.tag.send_apdu(cla, ins, p1, p2, bytes(data),
                                      check_status=expect_data)
        except self._CmdError as exc:
            raise TransportError("APDU transmit failed: %s" % exc)
        return bytes(resp)

    def close(self):
        try:
            self.clf.close()
        except Exception:
            pass


def open_transport(kind, reader_substr):
    """Open a transport. kind is 'auto', 'pcsc', or 'nfcpy'."""
    errors = []
    order = {
        "pcsc": ["pcsc"],
        "nfcpy": ["nfcpy"],
        "auto": ["pcsc", "nfcpy"],
    }[kind]
    for name in order:
        try:
            if name == "pcsc":
                return PcscTransport(reader_substr)
            return NfcpyTransport()
        except TransportError as exc:
            errors.append("%s: %s" % (name, exc))
        except ImportError as exc:
            errors.append("%s: library not installed (%s)" % (name, exc))
    raise TransportError("; ".join(errors))


# ---------------------------------------------------------------------------
# Token protocol
# ---------------------------------------------------------------------------
class Token:
    """Token2 single-profile programmable TOTP token (ISO 7816)."""

    def __init__(self, transport):
        self.t = transport
        self.key = DEVICE_SM4_KEY

    def get_info(self):
        """Read the serial and on-device UTC time. No auth required."""
        log.info("Reading token info")
        try:
            info = self.t.transmit(0x80, 0x41, 0x00, 0x00, unhexlify("0211"),
                                   expect_data=True)
        except TransportError:
            log.error("No response from tag")
            return {}
        info = bytes(info)
        serial_len = int(info[3])
        serial = info[4:4 + serial_len].decode("utf-8")
        time_offset = 4 + serial_len + 2
        secs = int.from_bytes(info[time_offset:time_offset + 4], "big")
        utc = datetime.fromtimestamp(secs, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return {"serial": serial, "time": utc}

    def authenticate(self):
        """Challenge-response handshake using the fixed device key."""
        log.info("Authenticating to token")
        try:
            challenge = self.t.transmit(0x80, 0x4B, 0x08, 0x00, unhexlify("00"),
                                        expect_data=True)
        except TransportError:
            log.error("No response from tag")
            return False
        challenge = bytes(challenge)
        log.debug("Challenge: %s", hexlify(challenge).upper())

        # Inflate the 8-byte challenge to a 16-byte block (append eight zeros),
        # then SM4-encrypt it to form the response.
        block = challenge + b"\x00" * 8
        response = SM4Key(self.key).encrypt(block)
        log.debug("Response:  %s", hexlify(response).upper())

        try:
            auth = self.t.transmit(0x80, 0xCE, 0x00, 0x00, response,
                                   expect_data=False)
        except TransportError:
            log.error("No response from tag")
            return False
        auth = bytes(auth)
        if auth[-2:] == unhexlify("9000"):
            log.info("Authentication succeeded")
            return True
        if auth[-2:] == unhexlify("6983"):
            log.info("Authentication failed: device key is locked")
            return False
        log.info("Authentication failed: %s", hexlify(auth).upper())
        return False

    def set_seed(self, seed_hex):
        """Set the OTP seed (hex string, up to 63 bytes)."""
        if len(seed_hex) % 2 != 0:
            raise ValueError("Seed hex-string length must be even.")
        int(seed_hex, 16)  # raises if not hex
        if len(seed_hex) > 63 * 2:
            raise ValueError("Seed is too long (more than 63 bytes).")

        seed = unhexlify(seed_hex)
        length = len(seed)

        if length == 32:
            # 32-byte seed: append a full pad block (0x80 + fifteen 0x00).
            seed_padded = seed + b"\x80" + b"\x00" * 15
            enc = SM4Key(self.key).encrypt(seed_padded)
            mac_packet = unhexlify("80C5010030") + enc
        else:
            # General case: ISO/IEC 9797-1 minimal padding, then SM4-ECB.
            if length % 16 != 0:
                seed += b"\x80" + b"\x00" * (15 - (length % 16))
            enc = SM4Key(self.key).encrypt(seed)
            mac_packet = unhexlify("80C50100" + format(len(enc), "02X")) + enc

        mac = self.calc_mac(mac_packet)
        log.info("Setting seed")
        try:
            self.t.transmit(0x84, 0xC5, 0x01, 0x00, enc + mac, expect_data=True)
        except TransportError:
            log.error("Status error or no response from tag")
            return False
        return True

    def set_config(self, utc_time, display_timeout, hmac_method, time_step):
        """
        Set the device configuration.

        display_timeout -- 0=15s, 1=30s, 2=60s, 3=120s.
        hmac_method     -- 1=SHA1, 2=SHA256.
        time_step       -- 1=30s, 2=60s.
        """
        if utc_time < 0 or utc_time > 0xFFFFFFFF:
            raise ValueError("Time stamp must fit in 4 bytes.")
        if not 0 <= display_timeout <= 3:
            raise ValueError("Display timeout must be 0-3.")
        if hmac_method not in (1, 2):
            raise ValueError("HMAC method must be 1 or 2.")
        if time_step not in (1, 2):
            raise ValueError("Time step must be 1 or 2.")

        t = format(utc_time, "08X")
        step = "1E" if time_step == 1 else "3C"
        tlv = (
            "8111"          # TLV_TAG_SYS_CONFG, length 0x11
            "1F01" + format(display_timeout, "02X") +   # display timeout
            "0F04" + t +    # UTC time
            "8606"          # TLV_TAG_TOTP_PARAM, length 6
            "0A01" + format(hmac_method, "02X") +       # HMAC algorithm
            "0D01" + step   # time step
        )
        data = unhexlify(tlv)
        mac_packet = unhexlify("80D4000013") + data
        mac = self.calc_mac(mac_packet)
        log.info("Setting config")
        try:
            self.t.transmit(0x84, 0xD4, 0x00, 0x00, data + mac, expect_data=True)
        except TransportError:
            log.error("Status error or no response from tag")
            return False
        return True

    def calc_mac(self, message):
        """ISO/IEC 9797-1 algorithm 1 MAC (SM4-CBC, IV=0, padding method 2)."""
        if len(message) % 16 != 0:
            message += b"\x80" + b"\x00" * (15 - (len(message) % 16))
        mac = SM4Key(self.key).encrypt(message, initial=b"\x00" * 16)
        return mac[-16:-16 + 4]  # first 4 bytes of the last block


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description=("Set the seed and configuration of a Token2 single-profile "
                     "programmable TOTP token."),
        epilog=("Example 1 (base32 + config): %(prog)s --seed "
                "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP --time 0 --step 1 --algo 1 --sleep 2 ; "
                "Example 2 (hex seed): %(prog)s --seed "
                "48656c6c6f21deadbeef48656c6c6f21deadbeef --hex true"))
    parser.add_argument("-l", "--log", type=str, default="CRITICAL",
                        help="Logging level: DEBUG, INFO, WARNING, ERROR, CRITICAL.")
    parser.add_argument("--transport", choices=["auto", "pcsc", "nfcpy"],
                        default="auto",
                        help="Reader backend. 'pcsc' = any PC/SC reader (pyscard), "
                             "'nfcpy' = PN533 USB reader. Default: auto (PC/SC first).")
    parser.add_argument("--reader", type=str,
                        help="PC/SC reader name substring (when several are connected).")

    g_seed = parser.add_argument_group("seed")
    g_seed.add_argument("-s", "--seed", type=str,
                        help="Seed in Base32 (max. 32 characters).")
    g_seed.add_argument("--hex", type=bool, default=0,
                        help="If set, --seed is treated as hex (no base32 conversion).")

    g_cfg = parser.add_argument_group("configuration")
    g_cfg.add_argument("-t", "--time", type=int,
                       help="UNIX timestamp. Use '0' for the current host time.")
    g_cfg.add_argument("-e", "--step", type=int, choices=range(1, 3),
                       help="OTP time step. 1=30s, 2=60s.")
    g_cfg.add_argument("-a", "--algo", type=int, choices=range(1, 3),
                       help="OTP algorithm. 1=SHA1, 2=SHA256.")
    g_cfg.add_argument("-p", "--sleep", type=int, choices=range(1, 5),
                       help="Screen sleep timeout. 1=15s, 2=30s, 3=60s, 4=120s.")
    args = parser.parse_args()

    # Logging.
    numeric = getattr(logging, args.log.upper(), None)
    if isinstance(numeric, int):
        logging.basicConfig(level=numeric,
                            format="%(asctime)s - %(name)s - %(levelname)s: %(message)s")

    if args.time is not None and (args.time < 0 or args.time > 2 ** 32):
        print("[*] Invalid UNIX timestamp.")
        return 1

    # All config arguments are required together.
    cfg_args = (args.time, args.step, args.algo, args.sleep)
    if any(a is not None for a in cfg_args) and any(a is None for a in cfg_args):
        print("[*] To set a configuration, all configuration arguments must be provided.")
        return 1

    # Open a reader.
    try:
        transport = open_transport(args.transport, args.reader)
    except TransportError as exc:
        print("[*] No reader found (%s)." % exc)
        return 2

    try:
        token = Token(transport)

        # Read info.
        info = token.get_info()
        if not info:
            print("[*] No response from token. Is it powered on?")
            return 3

        model = model_for_serial(info["serial"])
        if model:
            print(f"[*] Found {model} with serial {info['serial']} and UTC time {info['time']}")
        else:
            print(f"[*] Found token with serial {info['serial']} and UTC time {info['time']}")

        # Nothing to write? Done.
        if args.seed is None and args.time is None:
            return 0

        # Refuse to program a device whose serial is not a known Token2 model.
        if model is None:
            print("[*] Serial does not match a known Token2 programmable-token model; "
                  "refusing to program this device.")
            return 7

        # Authenticate.
        if not token.authenticate():
            print("[*] Authentication failed. Powered on? Wrong/locked token?")
            return 4

        # Set config.
        if args.time is not None:
            if args.time == 0:
                args.time = int(time())
            if not args.seed:
                print("[*] Setting the configuration without a seed (clears the current seed).")
            else:
                print("[*] Setting the configuration.")
            if token.set_config(args.time, args.sleep - 1, args.algo, args.step) is False:
                print("[*] Setting the configuration failed.")
                return 5

        # Set seed.
        if args.seed:
            if not args.hex:
                print("[*] Converting seed from base32.")
                decoded = base64.b32decode(args.seed.encode("ASCII"))
                seed_hex = hexlify(decoded).decode("utf-8")
            else:
                seed_hex = args.seed
            seed_hex = seed_hex.ljust(40, "0")  # pad to 20 bytes
            print(f"[*] Setting seed (hex): {seed_hex}")
            if token.set_seed(seed_hex) is False:
                print("[*] Setting the seed failed.")
                return 6
    finally:
        transport.close()

    print("[*] Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
