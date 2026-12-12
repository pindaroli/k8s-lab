"""Pydantic models for Tuya smart plug state and power telemetry."""

from datetime import datetime, timezone
from pydantic import BaseModel, Field


class DeviceChannel(BaseModel):
    channel_id: int = 0
    name: str = "Main channel"
    is_on: bool | None = None


class DeviceInfo(BaseModel):
    uuid: str
    name: str
    device_type: str = "tuya_plug"
    host: str
    protocol_version: float = 3.4
    protected: bool = False
    online: bool = False
    channels: list[DeviceChannel] = Field(default_factory=list)
    has_electricity_meter: bool = True


class ElectricityData(BaseModel):
    power_w: float
    voltage_v: float
    current_a: float
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
