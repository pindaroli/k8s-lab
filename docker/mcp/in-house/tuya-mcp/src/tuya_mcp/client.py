"""Local LAN client manager for Tuya devices via TinyTuya."""

import asyncio
import logging
from typing import Any

import tinytuya

from tuya_mcp.config import TuyaDeviceConfig, TuyaSettings
from tuya_mcp.devices import DeviceChannel, DeviceInfo, ElectricityData

logger = logging.getLogger(__name__)


class TuyaDeviceNotFoundError(Exception):
    """Raised when a device cannot be found by ID or name."""


class TuyaOperationError(Exception):
    """Raised when a local Tuya TCP operation fails."""


class TuyaProtectedDeviceError(Exception):
    """Raised when attempting to turn off or toggle a protected device (e.g. UPS)."""


class TuyaClientManager:
    """Stateless local-LAN manager for configured Tuya devices."""

    _instance: "TuyaClientManager | None" = None

    def __init__(self, settings: TuyaSettings | None = None) -> None:
        self.settings = settings or TuyaSettings()

    @classmethod
    def get_instance(cls, settings: TuyaSettings | None = None) -> "TuyaClientManager":
        if cls._instance is None:
            cls._instance = cls(settings)
        return cls._instance

    def _find_config(self, id_or_name: str) -> TuyaDeviceConfig:
        needle = id_or_name.strip().lower()
        for dev in self.settings.devices:
            if dev.id.lower() == needle or dev.name.lower() == needle:
                return dev
        for dev in self.settings.devices:
            if needle in dev.name.lower():
                return dev
        raise TuyaDeviceNotFoundError(
            f"Device '{id_or_name}' not found. Configured: {[d.name for d in self.settings.devices]}"
        )

    @staticmethod
    def _build_outlet(cfg: TuyaDeviceConfig) -> tinytuya.OutletDevice:
        dev = tinytuya.OutletDevice(cfg.id, cfg.host, cfg.key, version=cfg.version)
        dev.set_socketTimeout(3)
        dev.set_socketRetryLimit(2)
        return dev

    @staticmethod
    def _query_status_sync(cfg: TuyaDeviceConfig) -> dict[str, Any]:
        dev = TuyaClientManager._build_outlet(cfg)
        res = dev.status()
        if not isinstance(res, dict) or "dps" not in res:
            raise TuyaOperationError(f"Invalid Tuya response for '{cfg.name}' ({cfg.host}): {res}")
        return res["dps"]

    @staticmethod
    def _set_switch_sync(cfg: TuyaDeviceConfig, state: bool, dp_index: int = 1) -> dict[str, Any]:
        dev = TuyaClientManager._build_outlet(cfg)
        res = dev.turn_on(switch=dp_index) if state else dev.turn_off(switch=dp_index)
        if isinstance(res, dict) and "Error" in res:
            raise TuyaOperationError(f"Command failed for '{cfg.name}': {res}")
        return TuyaClientManager._query_status_sync(cfg)

    @staticmethod
    def _dps_to_device_info(cfg: TuyaDeviceConfig, dps: dict[str, Any] | None, online: bool) -> DeviceInfo:
        is_on = bool(dps.get("1")) if dps and "1" in dps else None
        has_meter = bool(
            dps and (cfg.dps_power in dps or cfg.dps_voltage in dps or cfg.dps_current in dps)
        )
        return DeviceInfo(
            uuid=cfg.id,
            name=cfg.name,
            host=cfg.host,
            protocol_version=cfg.version,
            protected=cfg.protected,
            online=online,
            channels=[DeviceChannel(channel_id=0, name="Main channel", is_on=is_on)],
            has_electricity_meter=has_meter,
        )

    async def list_devices(self, update: bool = True) -> list[DeviceInfo]:
        results: list[DeviceInfo] = []
        for cfg in self.settings.devices:
            if not update:
                results.append(self._dps_to_device_info(cfg, None, online=True))
                continue
            try:
                dps = await asyncio.to_thread(self._query_status_sync, cfg)
                results.append(self._dps_to_device_info(cfg, dps, online=True))
            except Exception as exc:
                logger.warning("Failed to poll Tuya device '%s': %s", cfg.name, exc)
                results.append(self._dps_to_device_info(cfg, None, online=False))
        return results

    async def get_device_info(self, id_or_name: str, update: bool = True) -> DeviceInfo:
        cfg = self._find_config(id_or_name)
        if not update:
            return self._dps_to_device_info(cfg, None, online=True)
        dps = await asyncio.to_thread(self._query_status_sync, cfg)
        return self._dps_to_device_info(cfg, dps, online=True)

    async def turn_on(self, id_or_name: str, channel: int = 0) -> DeviceInfo:
        cfg = self._find_config(id_or_name)
        dp_index = 1 if channel == 0 else channel
        dps = await asyncio.to_thread(self._set_switch_sync, cfg, True, dp_index)
        return self._dps_to_device_info(cfg, dps, online=True)

    async def turn_off(self, id_or_name: str, channel: int = 0) -> DeviceInfo:
        cfg = self._find_config(id_or_name)
        if cfg.protected:
            raise TuyaProtectedDeviceError(
                f"Operazione rifiutata: il dispositivo '{cfg.name}' ({cfg.id}) e protetto (UPS)."
            )
        dp_index = 1 if channel == 0 else channel
        dps = await asyncio.to_thread(self._set_switch_sync, cfg, False, dp_index)
        return self._dps_to_device_info(cfg, dps, online=True)

    async def toggle(self, id_or_name: str, channel: int = 0) -> DeviceInfo:
        cfg = self._find_config(id_or_name)
        if cfg.protected:
            raise TuyaProtectedDeviceError(
                f"Operazione rifiutata: il dispositivo '{cfg.name}' ({cfg.id}) e protetto (UPS)."
            )
        info = await self.get_device_info(id_or_name, update=True)
        current_on = bool(info.channels and info.channels[0].is_on)
        return await (self.turn_off(id_or_name, channel) if current_on else self.turn_on(id_or_name, channel))

    async def get_electricity(self, id_or_name: str) -> ElectricityData:
        cfg = self._find_config(id_or_name)
        dps = await asyncio.to_thread(self._query_status_sync, cfg)
        power_w = round(float(dps.get(cfg.dps_power, 0)) / 10.0, 2)
        voltage_v = round(float(dps.get(cfg.dps_voltage, 0)) / 10.0, 1)
        current_a = round(float(dps.get(cfg.dps_current, 0)) / 1000.0, 3)
        return ElectricityData(power_w=power_w, voltage_v=voltage_v, current_a=current_a)
