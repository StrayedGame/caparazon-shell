"""Ayuda común para las pruebas que necesitan ejecutar JavaScript con Node.

Si ``node`` falta, se ofrece instalarlo con el gestor de paquetes del sistema
en vez de omitir las pruebas sin preguntar. La decisión se toma una sola vez
por ejecución de pytest, aunque la llamen varios módulos.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest


@dataclass
class _State:
    checked: bool = False
    node_path: str | None = None
    skip_reason: str = "node no disponible"


_STATE = _State()


def _find_node() -> str | None:
    for name in ("node", "nodejs"):
        found = shutil.which(name)
        if found is not None:
            return found
    for candidate in (
        Path("/usr/bin/node"),
        Path("/usr/bin/nodejs"),
        Path("/usr/local/bin/node"),
        Path.home() / ".local" / "bin" / "node",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _install_command() -> list[str] | None:
    if shutil.which("pacman") is not None:
        base = ["pacman", "-S", "--needed", "nodejs"]
    elif shutil.which("apt-get") is not None:
        base = ["apt-get", "install", "-y", "nodejs"]
    elif shutil.which("dnf") is not None:
        base = ["dnf", "install", "-y", "nodejs"]
    else:
        return None
    if os.geteuid() == 0:
        return base
    sudo = shutil.which("sudo")
    if sudo is None:
        return None
    return [sudo, *base]


def _confirm_install(command: list[str]) -> bool | None:
    """Pregunta por la terminal real; ``None`` si no hay terminal interactiva."""
    prompt = (
        "\nLas pruebas JavaScript necesitan Node.js y no está instalado.\n"
        f"Se puede instalar con: {' '.join(command)}\n"
        "¿Instalarlo ahora? [s/N]: "
    )
    try:
        with Path("/dev/tty").open("w", encoding="utf-8") as tty:
            tty.write(prompt)
            tty.flush()
        with Path("/dev/tty").open("r", encoding="utf-8") as tty:
            answer = tty.readline()
    except OSError:
        return None
    return answer.strip().lower() in {"s", "si", "sí", "y", "yes"}


def _run_install(command: list[str]) -> bool:
    try:
        with (
            Path("/dev/tty").open("rb", buffering=0) as tty_in,
            Path("/dev/tty").open("wb", buffering=0) as tty_out,
        ):
            result = subprocess.run(  # noqa: S603
                command,
                stdin=tty_in,
                stdout=tty_out,
                stderr=tty_out,
                check=False,
            )
    except OSError:
        return False
    return result.returncode == 0


def _write_tty(message: str) -> None:
    try:
        with Path("/dev/tty").open("w", encoding="utf-8") as tty:
            tty.write(message)
            tty.flush()
    except OSError:
        pass


def require_node() -> str:
    """Devuelve la ruta de Node.js, ofreciendo instalarlo si falta."""
    if not _STATE.checked:
        _STATE.checked = True
        _STATE.node_path = _find_node()
        if _STATE.node_path is None:
            command = _install_command()
            if command is None:
                _STATE.skip_reason = (
                    "node no disponible (sin gestor de paquetes conocido)"
                )
                _write_tty(
                    "No se reconoce un gestor de paquetes para instalar "
                    "Node.js; las pruebas que lo necesitan se omitirán.\n",
                )
            else:
                decision = _confirm_install(command)
                if decision is None:
                    _STATE.skip_reason = "node no disponible"
                elif decision:
                    if _run_install(command):
                        _STATE.node_path = _find_node()
                    if _STATE.node_path is None:
                        _STATE.skip_reason = "node no disponible (falló la instalación)"
                        _write_tty(
                            "No se pudo instalar Node.js; las pruebas que "
                            "lo necesitan se omitirán.\n",
                        )
                else:
                    _STATE.skip_reason = "node no disponible (instalación rechazada)"
    if _STATE.node_path is None:
        pytest.skip(_STATE.skip_reason, allow_module_level=True)
    return _STATE.node_path
