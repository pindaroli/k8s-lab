"""REST API router mirroring meross-mcp endpoints."""

from fastapi import APIRouter, HTTPException, Query

from tuya_mcp.client import (
    TuyaClientManager,
    TuyaDeviceNotFoundError,
    TuyaOperationError,
    TuyaProtectedDeviceError,
)
from tuya_mcp.devices import DeviceInfo, ElectricityData

router = APIRouter(prefix="/api/v1/devices", tags=["Devices"])


@router.get("", response_model=list[DeviceInfo])
async def list_devices(update: bool = Query(default=True)) -> list[DeviceInfo]:
    mgr = TuyaClientManager.get_instance()
    return await mgr.list_devices(update=update)


@router.get("/{device_id}", response_model=DeviceInfo)
async def get_device(device_id: str, update: bool = Query(default=True)) -> DeviceInfo:
    mgr = TuyaClientManager.get_instance()
    try:
        return await mgr.get_device_info(device_id, update=update)
    except TuyaDeviceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TuyaOperationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{device_id}/on", response_model=DeviceInfo)
async def turn_on_device(device_id: str, channel: int = Query(default=0)) -> DeviceInfo:
    mgr = TuyaClientManager.get_instance()
    try:
        return await mgr.turn_on(device_id, channel=channel)
    except TuyaDeviceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TuyaOperationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{device_id}/off", response_model=DeviceInfo)
async def turn_off_device(device_id: str, channel: int = Query(default=0)) -> DeviceInfo:
    mgr = TuyaClientManager.get_instance()
    try:
        return await mgr.turn_off(device_id, channel=channel)
    except TuyaProtectedDeviceError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except TuyaDeviceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TuyaOperationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{device_id}/toggle", response_model=DeviceInfo)
async def toggle_device(device_id: str, channel: int = Query(default=0)) -> DeviceInfo:
    mgr = TuyaClientManager.get_instance()
    try:
        return await mgr.toggle(device_id, channel=channel)
    except TuyaProtectedDeviceError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except TuyaDeviceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TuyaOperationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{device_id}/power", response_model=ElectricityData)
async def get_electricity(device_id: str) -> ElectricityData:
    mgr = TuyaClientManager.get_instance()
    try:
        return await mgr.get_electricity(device_id)
    except TuyaDeviceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TuyaOperationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
