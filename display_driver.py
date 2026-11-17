import os
import shutil
import subprocess
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("DisplayDriver")

class LCDDisplayDriver:
    """
    Hardware abstraction driver for the Monitor-io LCD display.
    Supports:
    1. Native `lcdwrite` binary (shipped with Monitor-io Armbian image / poshsecurity repo).
    2. Fallback simulation mode for testing or debugging when running off-device.
    """

    KNOWN_LCDWRITE_PATHS = [
        "/root/lcdwrite",
        "/usr/local/bin/lcdwrite",
        "/usr/bin/lcdwrite",
        "/opt/monitor-io/lcdwrite",
        "/opt/custom-monitor/lcdwrite",
        "./lcdwrite"
    ]

    # Map user color names to lcdwrite flag values
    # Expecting: [-f] [-c <0|r|g|b|y|c|m|w>] [-1 "<line1>"] [-2 "<line2>"]
    COLOR_MAP = {
        "green": "g",
        "g": "g",
        "red": "r",
        "r": "r",
        "yellow": "y",
        "orange": "y",
        "y": "y",
        "blue": "b",
        "b": "b",
        "cyan": "c",
        "c": "c",
        "magenta": "m",
        "purple": "m",
        "m": "m",
        "white": "w",
        "w": "w",
        "off": "0",
        "black": "0",
        "0": "0"
    }

    # ANSI terminal color codes for simulation mode
    ANSI_COLORS = {
        "green": "\033[1;30;42m",
        "red": "\033[1;37;41m",
        "yellow": "\033[1;30;43m",
        "blue": "\033[1;37;44m",
        "cyan": "\033[1;30;46m",
        "magenta": "\033[1;37;45m",
        "white": "\033[1;30;47m",
        "off": "\033[0;37;40m",
        "reset": "\033[0m"
    }

    def __init__(self, binary_path=None):
        self.binary_path = binary_path or self.find_lcdwrite()
        self.simulation_mode = not (self.binary_path and os.path.isfile(self.binary_path) and os.access(self.binary_path, os.X_OK))
        
        if self.simulation_mode:
            logger.warning("lcdwrite binary not found or not executable. Operating in SIMULATION mode.")
        else:
            logger.info(f"Using lcdwrite binary at: {self.binary_path}")

    def find_lcdwrite(self):
        # Check system PATH
        path_in_env = shutil.which("lcdwrite")
        if path_in_env:
            return path_in_env
            
        # Check well-known locations
        for path in self.KNOWN_LCDWRITE_PATHS:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return os.path.abspath(path)
        return None

    def sanitize_text(self, text, max_len=16):
        """Standard 16x2 character display formatting"""
        if text is None:
            text = ""
        # Remove non-ascii or unprintable chars
        clean = "".join(ch for ch in str(text) if 32 <= ord(ch) <= 126)
        return clean[:max_len]

    def set_display(self, line1="", line2="", color="green"):
        """
        Updates LCD text and backlight color.
        line1: Text for first line (up to 16 chars)
        line2: Text for second line (up to 16 chars)
        color: Backlight color ('green', 'red', 'yellow', 'blue', 'cyan', 'magenta', 'white', 'off')
        """
        l1 = self.sanitize_text(line1)
        l2 = self.sanitize_text(line2)
        color_normalized = self.COLOR_MAP.get(str(color).lower(), "green")

        if self.simulation_mode:
            self._render_simulation(l1, l2, color_normalized)
            return True

        # Try executing lcdwrite with standard flag styles
        success = self._run_lcdwrite(l1, l2, color_normalized)
        return success

    def _run_lcdwrite(self, l1, l2, color):
        """
        Executes lcdwrite:
        Expecting: [-f] [-c <0|r|g|b|y|c|m|w>] [-1 "<line1>"] [-2 "<line2>"]
        """
        color_code = self.COLOR_MAP.get(str(color).lower(), "g")
        cmd = [self.binary_path, "-f", "-c", color_code, "-1", l1, "-2", l2]
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
            if res.returncode == 0:
                return True
            else:
                logger.warning(f"lcdwrite returned code {res.returncode}: {res.stderr.decode('utf-8', errors='ignore')}")
        except Exception as e:
            logger.error(f"Error running lcdwrite: {e}")
        return False

    def _render_simulation(self, l1, l2, color):
        c_code = self.ANSI_COLORS.get(color, self.ANSI_COLORS["green"])
        reset = self.ANSI_COLORS["reset"]
        padded_l1 = f" {l1.ljust(16)} "
        padded_l2 = f" {l2.ljust(16)} "
        border = "+------------------+"
        
        logger.info(
            f"\n[LCD SIMULATION: {color.upper()}]\n"
            f"{border}\n"
            f"|{c_code}{padded_l1}{reset}|\n"
            f"|{c_code}{padded_l2}{reset}|\n"
            f"{border}"
        )

    def clear(self):
        return self.set_display("", "", "off")

