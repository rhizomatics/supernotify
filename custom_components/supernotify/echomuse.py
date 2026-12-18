"""Optional private inbox lights via the EchoMuse controller's ESPHome action."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.const import EVENT_SERVICE_REGISTERED
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.selector import (
    ColorRGBSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .compat import vol

from .const import PRIORITY_VALUES

if TYPE_CHECKING:
    from homeassistant.core import Event, HomeAssistant
    from . import SupernotifyConfigEntry

_LOGGER = logging.getLogger(__name__)
CONF_ECHOMUSE = "echomuse"
ALL = "*"
OFF = "off"
MAC = vol.Match(r"^[0-9a-f]{12}$")
OPTIONS = {
    "motion": ["pulse", "flash", "spin", "rotate", "solid"],
    "period": ["800", "1000", "1200", "1500", "1800", "2000", "3000", "4000", "5000", "6000", "8000", "10000"],
    "sound": [
        "Silent",
        "Gentle pulse",
        "Echo 01 · Classic",
        "Echo 02 · Rising",
        "Echo 03 · Resonant",
        "Silver bells",
        "Soft bell",
        "Rising third",
        "Upward steps",
        "Double knock",
        "Water drop",
        "Ripple",
        "Twilight",
        "Bright bells",
        "Low double",
        "Soft double",
        "Warning double",
        "Attention double",
        "Alarm",
    ],
    "volume": [str(i) for i in range(101)],
    "frequency": [str(i) for i in range(1, 13)],
}
ROUTE = vol.Schema({
    vol.Required("controller"): MAC,
    vol.Required("dots"): vol.All([vol.Any(ALL, MAC)], vol.Length(min=1)),
    vol.Optional("color"): ColorRGBSelector(),
    **{vol.Optional(k): vol.In(["inherit", *values]) for k, values in OPTIONS.items()},
})


def discover(hass: HomeAssistant) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """Match EchoMuse voice endpoints to the controller on the same host."""
    registry = dr.async_get(hass)
    controllers = {}
    dots = {}
    hosts = {}
    candidates = []
    for entry in hass.config_entries.async_entries("esphome"):
        mac = (entry.unique_id or "").replace(":", "").lower()
        host = entry.data.get("host")
        if entry.disabled_by or not host or not re.fullmatch("[0-9a-f]{12}", mac):
            continue
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if device.manufacturer != "EchoMuse" or device.disabled_by:
                continue
            name = device.name_by_user or device.name or entry.title
            if device.model == "Controller":
                controllers[mac] = f"{name} ({host})"
                hosts[host] = mac
            elif (device.model or "").startswith("Echo Dot") and (device.name or "").endswith(" Voice Assistant"):
                candidates.append((mac, name.removesuffix(" Voice Assistant"), host))
    for mac, name, host in candidates:
        if host in hosts:
            dots[mac] = (name, hosts[host])
    return controllers, dots


def recipient_fields(hass: HomeAssistant, saved: dict[str, Any]) -> dict[Any, Any]:
    controllers, dots = discover(hass)
    if not controllers and not saved:
        return {}
    if saved:
        controllers.setdefault(saved["controller"], "Unavailable controller")
        for mac in saved["dots"]:
            if mac != ALL:
                dots.setdefault(mac, ("Unavailable Dot", saved["controller"]))
    options: list[SelectOptionDict] = [{"value": OFF, "label": "Disabled"}]
    options.extend(SelectOptionDict(value=mac, label=name) for mac, name in controllers.items())
    targets: list[SelectOptionDict] = [{"value": ALL, "label": "All Dots"}]
    for mac, (name, owner) in sorted(dots.items(), key=lambda item: item[1][0]):
        label = name if len(controllers) == 1 else f"{name} — {controllers[owner]}"
        targets.append({"value": mac, "label": label})
    overrides = {}
    for name, values in OPTIONS.items():
        choices: list[SelectOptionDict] = [{"value": "inherit", "label": "Inherit from EchoMuse"}]
        for value in values:
            label = {
                "period": value + " ms",
                "frequency": ("1" if value == "1" else "1/" + value) + "×",
                "volume": value + "%",
                "motion": value.title(),
            }.get(name, value)
            choices.append({"value": value, "label": label})
        overrides[vol.Optional(name, default=saved.get(name, vol.UNDEFINED))] = SelectSelector(
            SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
        )
    return {
        vol.Optional(CONF_ECHOMUSE): section(
            vol.Schema({
                vol.Optional("controller", default=saved.get("controller", OFF)): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional("dots", default=saved.get("dots", [])): SelectSelector(
                    SelectSelectorConfig(options=targets, multiple=True, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional("color", default=saved.get("color", vol.UNDEFINED)): ColorRGBSelector(),
                **overrides,
            }),
            {"collapsed": not saved},
        )
    }


def validate_route(hass: HomeAssistant, route: dict[str, Any], saved: dict[str, Any]) -> bool:
    if route.get("controller", OFF) == OFF or route == saved:
        return True
    controllers, dots = discover(hass)
    selected = route.get("dots", [])
    owner = route["controller"]
    return bool(
        owner in controllers
        and ("color" not in route or any(route["color"]))
        and selected
        and (selected == [ALL] or all(mac in dots and dots[mac][1] == owner for mac in selected))
    )


def opaque_id(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def snapshots(entry: SupernotifyConfigEntry) -> dict[str, dict[str, Any]]:
    """One profile family per recipient, one activation per pending copy and revision."""
    inbox = entry.runtime_data.inbox
    result: dict[str, dict[str, Any]] = {}
    for sub_id, sub in entry.subentries.items():
        if sub.subentry_type != "recipient" or not (route := sub.data.get(CONF_ECHOMUSE)):
            continue
        person = sub.data.get("person")
        if not person:
            continue
        recipient = inbox.people.people.get(person)
        if not recipient or not recipient.enabled or route["controller"] == OFF:
            continue
        state = result.setdefault(route["controller"], {"profiles": {}, "active": {}})
        group = opaque_id(entry.entry_id, sub_id)
        profile = {"label": sub.title.removeprefix("Recipient - ")[:100] or "Recipient", "dots": route["dots"]}
        if "color" in route:
            profile["color"] = route["color"]
        for field in OPTIONS:
            value = route.get(field, "inherit")
            if value != "inherit":
                profile[field] = int(value) if field in ("period", "frequency", "volume") else value
        state["profiles"][group] = profile
        for item in inbox.items.values():
            if item.person == person and item.status == "pending" and item.priority in PRIORITY_VALUES:
                key = opaque_id(group, item.notification_id, item.revision)
                state["active"][key] = group + "/" + item.priority
    return result


@callback
def attach(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """Reconcile the catalog on setup or change. Renew only references every 40 seconds."""
    lock = asyncio.Lock()
    stopped = asyncio.Event()
    registered_profiles: dict[str, str] = {}

    async def sync(_event: object = None) -> None:
        async with lock:
            if stopped.is_set():
                return
            by_controller = snapshots(entry)
            services = hass.services.async_services().get("esphome", {})
            for name in list(services):
                match = re.fullmatch(r"echomuse_controller_managed_active_([a-f0-9]{12})", name)
                if not match:
                    continue
                mac = match[1]
                register = f"echomuse_controller_managed_profiles_{mac}"
                if register not in services:
                    continue
                state = by_controller.get(mac, {"profiles": {}, "active": {}})
                profiles = json.dumps(state["profiles"], separators=(",", ":"))
                try:
                    if registered_profiles.get(mac) != profiles:
                        await hass.services.async_call(
                            "esphome", register, {"source": "supernotify", "profiles": profiles}, blocking=True
                        )
                        registered_profiles[mac] = profiles
                    if stopped.is_set():
                        return
                    active = json.dumps(state["active"], separators=(",", ":"))
                    await hass.services.async_call(
                        "esphome", name, {"source": "supernotify", "active": active}, blocking=True
                    )
                except Exception as err:
                    registered_profiles.pop(mac, None)
                    _LOGGER.warning("EchoMuse refresh failed (%s), retrying", type(err).__name__)

    @callback
    def registered(event: Event) -> None:
        if event.data.get("domain") == "esphome" and event.data.get("service", "").startswith(
            "echomuse_controller_managed_"
        ):
            registered_profiles.clear()
            hass.async_create_task(sync())

    @callback
    def stop() -> None:
        stopped.set()

    entry.async_on_unload(stop)
    entry.async_on_unload(hass.bus.async_listen("supernotify_inbox_changed", sync))
    entry.async_on_unload(hass.bus.async_listen(EVENT_SERVICE_REGISTERED, registered))
    entry.async_on_unload(async_track_time_interval(hass, sync, timedelta(seconds=40)))
    hass.async_create_task(sync())
