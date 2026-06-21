#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Token2 single-profile programmable TOTP token — simple GUI.
#
# A small tkinter front-end that shells out to token2_config.py to burn a seed
# and configuration. Optional "QR from Screen" reads an otpauth:// QR code shown
# anywhere on screen and fills the form from it.

import os
import sys
import base64
import random
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox

# Optional screen-QR support. Imported lazily so the GUI still runs without the
# Pillow / pyzbar dependencies (the "QR from Screen" button is disabled then).
try:
    if sys.platform.startswith("lin"):
        import pyscreenshot as ImageGrab
    else:
        from PIL import ImageGrab
    from pyzbar.pyzbar import decode as qr_decode
    QR_AVAILABLE = True
except Exception:
    QR_AVAILABLE = False


# The CLI lives next to this file.
CONFIG_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "token2_config.py")


class Token2ConfigGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Token2 Burner GUI")
        self.create_widgets()

    def create_widgets(self):
        self.seed_label = ttk.Label(self.root, text="Seed:")
        self.seed_entry = ttk.Entry(self.root, width=60)
        self.random_button = ttk.Button(self.root, text="Random",
                                         command=self.generate_random_seed)
        self.from_screen_button = ttk.Button(self.root, text="QR from Screen",
                                              command=self.from_screen)
        if not QR_AVAILABLE:
            self.from_screen_button.state(["disabled"])

        self.step_label = ttk.Label(self.root, text="Time Step:")
        self.step_combobox = ttk.Combobox(self.root, values=["30s (1)", "60s (2)"],
                                           state="readonly")
        self.step_combobox.set("30s (1)")

        self.algo_label = ttk.Label(self.root, text="Algorithm:")
        self.algo_combobox = ttk.Combobox(self.root, values=["SHA1 (1)", "SHA256 (2)"],
                                           state="readonly")
        self.algo_combobox.set("SHA1 (1)")

        self.sleep_label = ttk.Label(self.root, text="Sleep Timeout:")
        self.sleep_combobox = ttk.Combobox(
            self.root, values=["15s (1)", "30s (2)", "60s (3)", "120s (4)"],
            state="readonly")
        self.sleep_combobox.set("15s (1)")

        self.config_button = ttk.Button(self.root, text="Burn seed",
                                        command=self.configure_token)

        # Layout.
        self.seed_label.grid(row=0, column=0, padx=10, pady=5, sticky="w")
        self.seed_entry.grid(row=0, column=1, padx=10, pady=5, sticky="w")
        self.random_button.grid(row=0, column=2, padx=10, pady=5, sticky="w")
        self.from_screen_button.grid(row=0, column=3, padx=10, pady=5, sticky="w")

        self.step_label.grid(row=1, column=0, padx=10, pady=5, sticky="w")
        self.step_combobox.grid(row=1, column=1, padx=10, pady=5, sticky="w")

        self.algo_label.grid(row=1, column=2, padx=10, pady=5, sticky="w")
        self.algo_combobox.grid(row=1, column=3, padx=10, pady=5, sticky="w")

        self.sleep_label.grid(row=2, column=0, padx=10, pady=5, sticky="w")
        self.sleep_combobox.grid(row=2, column=1, padx=10, pady=5, sticky="w")

        self.config_button.grid(row=3, column=0, columnspan=4, padx=10, pady=10)

    def _combo_value(self, combobox):
        """Extract the numeric choice from a 'Label (N)' combobox entry."""
        return combobox.get().split("(")[-1].strip(")")

    def configure_token(self):
        seed = self.seed_entry.get().strip()
        if not seed:
            messagebox.showwarning("No seed", "Enter or generate a seed first.")
            return
        command = [
            sys.executable, CONFIG_SCRIPT,
            "--seed", seed,
            "--step", self._combo_value(self.step_combobox),
            "--algo", self._combo_value(self.algo_combobox),
            "--sleep", self._combo_value(self.sleep_combobox),
            "--time", "0",
        ]
        try:
            subprocess.run(command, check=True)
            messagebox.showinfo("Success", "Burn operation successful!")
        except subprocess.CalledProcessError:
            messagebox.showerror(
                "Error",
                "An error occurred during configuration. Make sure the device "
                "is powered on and placed on the reader, and that all modules "
                "are installed.")

    def generate_random_seed(self):
        random_bytes = bytearray(random.getrandbits(8) for _ in range(20))
        seed = base64.b32encode(random_bytes).decode("utf-8")
        self.seed_entry.delete(0, tk.END)
        self.seed_entry.insert(0, seed)

    def from_screen(self):
        if not QR_AVAILABLE:
            messagebox.showwarning(
                "QR unavailable",
                "Screen-QR reading needs the 'pyzbar' and 'Pillow' "
                "(or 'pyscreenshot' on Linux) packages.")
            return
        screenshot = ImageGrab.grab()
        decoded = qr_decode(screenshot)
        if not decoded:
            messagebox.showwarning("No QR Code", "No QR code found on the screen.")
            return
        self.fill_form_from_qr(decoded[0].data.decode("utf-8"))

    def fill_form_from_qr(self, qr_data):
        # otpauth://totp/Label?secret=...&algorithm=...&period=...
        try:
            parts = qr_data.split("?")[1].split("&")
            data = dict(p.split("=", 1) for p in parts if "=" in p)
            secret = data["secret"]
        except (IndexError, KeyError, ValueError):
            messagebox.showwarning("Bad QR", "The QR code is not an otpauth:// secret.")
            return

        self.seed_entry.delete(0, tk.END)
        # Pad the base32 secret to 32 characters with 'A' (base32 zero).
        padded = secret.upper() + "A" * max(0, 32 - len(secret))
        self.seed_entry.insert(0, padded)

        lower = qr_data.lower()
        self.algo_combobox.set("SHA256 (2)" if "algorithm=sha256" in lower else "SHA1 (1)")
        self.step_combobox.set("60s (2)" if "period=60" in lower else "30s (1)")


if __name__ == "__main__":
    root = tk.Tk()
    app = Token2ConfigGUI(root)
    root.mainloop()
