"""Telemetria reale del PC (psutil, nvidia-smi) e meteo opzionale (Open-Meteo, senza chiave)."""

import asyncio
import shutil
import subprocess
import time
from pathlib import Path

import aiohttp
import psutil

WEATHER_TTL = 600
MAX_CPU_BARS = 8


def _grouped_cpu(per_thread: list[float]) -> list[int]:
    """Riduce i thread a massimo MAX_CPU_BARS barre (medie di gruppi contigui)."""
    bars = min(MAX_CPU_BARS, psutil.cpu_count(logical=False) or len(per_thread), len(per_thread))
    out = []
    for i in range(bars):
        group = per_thread[i * len(per_thread) // bars : (i + 1) * len(per_thread) // bars]
        out.append(round(sum(group) / len(group)))
    return out


class Telemetry:
    def __init__(self, settings):
        self.settings = settings
        self._net = psutil.net_io_counters()
        self._net_at = time.monotonic()
        self._gpu = None
        self._gpu_at = 0.0
        self._nvidia = shutil.which("nvidia-smi")
        self._weather = None
        self._weather_city = None
        self._weather_at = 0.0
        self._weather_task: asyncio.Task | None = None
        psutil.cpu_percent(percpu=True)

    def _read_gpu(self):
        try:
            out = subprocess.run(
                [self._nvidia, "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.splitlines()[0]
            load, temp = (int(x) for x in out.split(","))
            return {"load": load, "temp": temp}
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            return None

    async def _refresh_weather(self, city: str):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                async with session.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": city, "count": "1", "language": "it"},
                ) as response:
                    place = (await response.json())["results"][0]
                async with session.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": str(place["latitude"]),
                        "longitude": str(place["longitude"]),
                        "current": "temperature_2m,relative_humidity_2m,surface_pressure",
                    },
                ) as response:
                    now = (await response.json())["current"]
            self._weather = {
                "place": place["name"],
                "temp": now["temperature_2m"],
                "humidity": now["relative_humidity_2m"],
                "pressure": round(now["surface_pressure"]),
            }
        except Exception as exc:
            print(f"[meteo] non disponibile: {exc}")
            self._weather = None

    def _weather_for_city(self):
        city = self.settings["city"]
        if not city:
            return None
        busy = self._weather_task and not self._weather_task.done()
        stale = city != self._weather_city or time.monotonic() - self._weather_at > WEATHER_TTL
        if stale and not busy:
            if city != self._weather_city:
                self._weather = None
            self._weather_city, self._weather_at = city, time.monotonic()
            self._weather_task = asyncio.create_task(self._refresh_weather(city))
        return self._weather

    async def snapshot(self) -> dict:
        now = time.monotonic()
        net = psutil.net_io_counters()
        span = max(now - self._net_at, 0.001)
        up = (net.bytes_sent - self._net.bytes_sent) * 8 / span / 1e6
        down = (net.bytes_recv - self._net.bytes_recv) * 8 / span / 1e6
        self._net, self._net_at = net, now

        if self._nvidia and now - self._gpu_at > 3:
            self._gpu_at = now
            self._gpu = await asyncio.to_thread(self._read_gpu)

        per_thread = psutil.cpu_percent(percpu=True)
        battery = psutil.sensors_battery()
        disk = psutil.disk_usage(Path(__file__).anchor)
        return {
            "cpu": _grouped_cpu(per_thread),
            "cpu_total": round(sum(per_thread) / len(per_thread)),
            "ram": round(psutil.virtual_memory().percent),
            "swap": round(psutil.swap_memory().percent),
            "disk": round(disk.percent),
            "up_mbps": round(max(up, 0), 2),
            "down_mbps": round(max(down, 0), 2),
            "uptime": int(time.time() - psutil.boot_time()),
            "processes": len(psutil.pids()),
            "battery": None if battery is None else {"percent": round(battery.percent), "plugged": battery.power_plugged},
            "gpu": self._gpu,
            "weather": self._weather_for_city(),
        }
