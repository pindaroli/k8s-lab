"""FastMCP server exposing local Tuya smart plug tools."""

from fastmcp import FastMCP

from tuya_mcp.client import TuyaClientManager
from tuya_mcp.devices import DeviceInfo, ElectricityData

mcp = FastMCP("tuya-mcp")


@mcp.tool()
async def tuya_list_devices(update: bool = True) -> list[DeviceInfo]:
    """List all configured local Tuya smart plugs and their current power state."""
    return await TuyaClientManager.get_instance().list_devices(update=update)


@mcp.tool()
async def tuya_get_device_state(device_id_or_name: str, update: bool = True) -> DeviceInfo:
    """Get detailed state for a single local Tuya smart plug by ID or name."""
    return await TuyaClientManager.get_instance().get_device_info(device_id_or_name, update=update)


@mcp.tool()
async def tuya_turn_on(device_id_or_name: str, channel: int = 0) -> DeviceInfo:
    """Turn on a local Tuya smart plug."""
    return await TuyaClientManager.get_instance().turn_on(device_id_or_name, channel=channel)


@mcp.tool()
async def tuya_turn_off(device_id_or_name: str, channel: int = 0) -> DeviceInfo:
    """Turn off a local Tuya smart plug."""
    return await TuyaClientManager.get_instance().turn_off(device_id_or_name, channel=channel)


@mcp.tool()
async def tuya_toggle(device_id_or_name: str, channel: int = 0) -> DeviceInfo:
    """Toggle power state of a local Tuya smart plug."""
    return await TuyaClientManager.get_instance().toggle(device_id_or_name, channel=channel)


@mcp.tool()
async def tuya_get_electricity(device_id_or_name: str) -> ElectricityData:
    """Read instant power consumption telemetry (Watts, Volts, Amperes) from a local Tuya smart plug."""
    return await TuyaClientManager.get_instance().get_electricity(device_id_or_name)
