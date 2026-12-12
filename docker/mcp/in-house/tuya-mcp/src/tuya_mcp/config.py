"""Configuration settings for Tuya Dual Gateway."""

import json
import os
from dataclasses import dataclass, field


@dataclass
class TuyaDeviceConfig:
    """Static configuration for a single local Tuya device."""

    name: str
    id: str
    key: str
    host: str
    version: float = 3.4
    protected: bool = False
    dps_current: str = "21"
    dps_power: str = "22"
    dps_voltage: str = "23"


@dataclass
class TuyaSettings:
    """Gateway settings loaded from environment variables."""

    host: str = field(default_factory=lambda: os.getenv("TUYA_GATEWAY_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("TUYA_GATEWAY_PORT", "8113")))
    devices: list[TuyaDeviceConfig] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.devices:
            raw = os.getenv("TUYA_DEVICES_JSON", "[]")
            parsed = json.loads(raw) if raw.strip() else []
            self.devices = [
                TuyaDeviceConfig(
                    name=item["name"],
                    id=item["id"],
                    key=item["key"],
                    host=item["host"],
                    version=float(item.get("version", 3.4)),
                    protected=bool(item.get("protected", False)),
                    dps_current=str(item.get("dps_current", "21")),
                    dps_power=str(item.get("dps_power", "22")),
                    dps_voltage=str(item.get("dps_voltage", "23")),
                )
                for item in parsed
            ]
