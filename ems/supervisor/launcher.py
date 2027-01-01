"""Generate service definitions for inspection. Enrollment is a separate operator action."""

import plistlib
import sys
from pathlib import Path


def launcher(home: Path, platform: str, interpreter: Path) -> tuple[str, bytes]:
    command = [str(interpreter), "-I", "-S", str(home / "supervisor.pyz"), "container", "run"]
    if platform == "darwin":
        label = "com.jeroenniesen.ems.container"
        return label + ".plist", plistlib.dumps(
            {
                "Label": label,
                "ProgramArguments": command,
                "KeepAlive": True,
                "ThrottleInterval": 30,
                "RunAtLoad": True,
            }
        )
    # systemd parses specifiers, environment substitutions and its own quoting.
    # Do not generate a service for paths requiring escaping.
    if any(any(c in arg for c in '%$"\\\r\n') for arg in command):
        raise ValueError("unsupported path")
    args = " ".join(f'"{arg}"' for arg in command)
    return (
        "ems-container.service",
        f"""[Unit]
Description=EMS container supervisor

[Service]
ExecStart={args}
Restart=always
RestartSec=30
UMask=0077
NoNewPrivileges=yes

[Install]
WantedBy=default.target
""".encode(),
    )


def service_file(home: Path) -> tuple[str, bytes]:
    return launcher(home, sys.platform, Path(sys.executable).resolve(strict=True))
