"""La línea del muestreo lleva los siete valores que la shell consume."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY_ROOT / "modules" / "bar" / "resource-monitor.sh"


def test_the_sampler_emits_seven_fields() -> None:
    """La primera línea del script tiene siete campos y ninguno es un icono."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash no disponible")
    runner = bash or "bash"
    with pytest.raises(subprocess.TimeoutExpired) as excinfo:
        _ = subprocess.run(  # noqa: S603
            [runner, str(SCRIPT)],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    stdout = excinfo.value.stdout
    assert stdout is not None
    # Al agotarse el tiempo, TimeoutExpired guarda bytes aunque se pida texto.
    first = stdout.decode().strip().splitlines()[0]
    fields = first.split()
    assert len(fields) == 7
    assert fields[5] in {"performance", "balanced", "power-saver"}
    assert fields[6].isdigit()
    assert all(field.isdigit() and 0 <= int(field) <= 100 for field in fields[:5])


def test_the_sampler_reads_gpu_usage_from_amd_intel_and_nvidia() -> None:
    """La GPU se mide en amdgpu, i915 (RC6) y NVIDIA sin despertar el dGPU."""
    contents = SCRIPT.read_text(encoding="utf-8")

    assert "gpu_busy_percent" in contents
    assert "rc6_residency_ms" in contents
    assert "nvidia-smi" in contents
    assert '!= "suspended"' in contents


def test_the_network_percentage_does_not_vanish_on_fast_links() -> None:
    """Un enlace de 1 Gbps o WiFi usa 100 Mbps como tope del porcentaje."""
    contents = SCRIPT.read_text(encoding="utf-8")

    assert "speed=100" in contents
    assert "speed > 100" in contents
