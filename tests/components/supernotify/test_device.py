from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock, patch

from custom_components.supernotify.const import CONF_DEVICE_DISCOVERY, CONF_DEVICE_DOMAIN
from custom_components.supernotify.device import TrackedDeviceDetails, discover_delivery_targets
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.model import SelectionRule

from .hass_setup_lib import register_device, register_mobile_app, set_state

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def test_discover_devices_finds_nothing(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    assert hass_api.devices.discover_devices("nosuchdomain") == []


def test_discover_devices_finds_only_devices_for_domain(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="00001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_01",
        title="test fixture",
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_02",
        title="2nd test fixture",
    )
    register_device(
        hass_api,
        device_id="20001111222233334444555566667777",
        domain="integration_testing",
        domain_id="itest_01",
        title="integration test fixture",
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_02",
        identifiers={("unit_testing", "weird", "triple_identifier")},
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_02",
        title="Broken device",
        identifiers={("unit_testing",)},
    )

    devices = hass_api.devices.discover_devices("unit_testing")
    assert len(devices) == 3
    assert devices[0].identifiers == {("unit_testing", "test_01")}
    assert devices[1].identifiers == {("unit_testing", "test_02")}
    assert devices[2].identifiers == {("unit_testing", "weird", "triple_identifier")}  # type: ignore


def test_discover_devices_filters_models(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="00001111222233334444555566667777",
        domain="testing",
        domain_id="test_01",
        title="test fixture",
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="testing",
        domain_id="test_02",
        model="Unit",
        title="2nd test fixture",
    )
    register_device(
        hass_api,
        device_id="20001111222233334444555566667777",
        domain="testing",
        domain_id="test_03",
        model="Integration",
        title="2nd test fixture",
    )

    devices = hass_api.devices.discover_devices("testing", device_model_select=SelectionRule(["Uni.*"]))
    assert len(devices) == 1
    assert devices[0].identifiers == {("testing", "test_02")}

    devices = hass_api.devices.discover_devices("testing", device_model_select=SelectionRule({"exclude": ["Uni.*"]}))
    assert len(devices) == 2
    assert devices[0].identifiers == {("testing", "test_01")}
    assert devices[1].identifiers == {("testing", "test_03")}


def test_device_info_equality() -> None:
    d1 = TrackedDeviceDetails(device_id="abc", device_name="My Device")
    d2 = TrackedDeviceDetails(device_id="abc", device_name="My Device")
    d3 = TrackedDeviceDetails(device_id="xyz", device_name="Other")
    assert d1 == d2
    assert d1 != d3
    assert d1 != None  # noqa: RUF100, E711


def test_build_mobile_app_cache_no_entity_registry(mock_hass: HomeAssistant) -> None:
    # Lines 407-408: logs warning when entity registry unavailable
    hass_api = HomeAssistantAPI(mock_hass)
    with patch.object(hass_api, "entity_registry", return_value=None):
        hass_api.devices.build_mobile_app_cache()  # should not raise


def test_discover_devices_skips_disabled(hass: HomeAssistant) -> None:
    # Line 477: disabled devices are skipped
    from homeassistant.helpers.device_registry import DeviceEntryDisabler

    hass_api = HomeAssistantAPI(hass)
    dev_entry = register_device(hass_api, domain="test_disabled", domain_id="dd_01")
    dev_reg = hass_api.device_registry()
    if dev_entry and dev_reg:
        dev_reg.async_update_device(dev_entry.id, disabled_by=DeviceEntryDisabler.USER)
    devices = hass_api.devices.discover_devices("test_disabled")
    assert len(devices) == 0


def test_mobile_app_by_tracker_unknown(hass: HomeAssistant) -> None:
    # Line 470
    hass_api = HomeAssistantAPI(hass)
    assert hass_api.devices.mobile_app_by_tracker("device_tracker.nope") is None


def test_build_mobile_app_cache_warns_when_no_notify_service(hass: HomeAssistant) -> None:
    # Line 499: no matching notify.* service found for a discovered mobile_app device
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="30001111222233334444555566667777",
        domain="mobile_app",
        domain_id="no_notify_service",
        title="No Notify Phone",
    )
    hass_api.devices.build_mobile_app_cache()
    found = hass_api.devices.mobile_app_by_id("mobile_app_no_notify_phone")
    assert found is not None
    assert found.action is None


def test_build_mobile_app_cache_handles_device_exception(hass: HomeAssistant) -> None:
    # Lines 522-523: a failure examining one device is logged, not raised
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api, device_id="40001111222233334444555566667777", domain="mobile_app", domain_id="broken_device"
    )
    with patch.object(hass_api, "has_service", side_effect=RuntimeError("boom")):
        hass_api.devices.build_mobile_app_cache()  # should not raise
    assert hass_api.devices.mobile_app_by_device_id("40001111222233334444555566667777") is None


def test_discover_devices_no_device_registry(hass: HomeAssistant) -> None:
    # Lines 554-555
    hass_api = HomeAssistantAPI(hass)
    with patch.object(hass_api, "device_registry", return_value=None):
        assert hass_api.devices.discover_devices("mobile_app") == []


def test_discover_devices_filters_os_area_and_labels(hass: HomeAssistant) -> None:
    # Lines 579-583, 585-587, 589-591
    hass_api = HomeAssistantAPI(hass)
    register_mobile_app(hass_api, person="person.filter_test", device_name="filterphone", os_name="iOS")

    assert hass_api.devices.discover_devices("mobile_app", device_os_select=SelectionRule(["Android"])) == []
    assert hass_api.devices.discover_devices("mobile_app", device_area_select=SelectionRule(["kitchen"])) == []
    assert hass_api.devices.discover_devices("mobile_app", device_label_select=SelectionRule(["urgent"])) == []


def test_discover_devices_logs_unexpected_device_without_id(hass: HomeAssistant) -> None:
    # Line 612
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="60001111222233334444555566667777",
        domain="unit_testing",
        domain_id="empty_id",
        identifiers={()},
    )
    devices = hass_api.devices.discover_devices("unit_testing")
    assert devices == []


def test_domain_for_device_no_match_returns_none(hass: HomeAssistant) -> None:
    # Lines 632-636
    hass_api = HomeAssistantAPI(hass)
    dev_entry = register_device(
        hass_api, device_id="50001111222233334444555566667777", domain="unit_testing", domain_id="dfd_01"
    )
    assert dev_entry is not None
    assert hass_api.devices.domain_for_device(dev_entry.id, ["some_other_domain"]) is None


def test_build_mobile_app_cache_drops_a_device_that_has_gone(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    device = register_mobile_app(hass_api, person="person.gone_test", device_name="Old Phone")
    assert device is not None
    assert hass_api.devices.mobile_app_by_id("mobile_app_old_phone") is not None

    hass_api.device_registry().async_remove_device(device.id)  # type: ignore[union-attr]
    hass_api.devices.build_mobile_app_cache()

    assert hass_api.devices.mobile_app_by_id("mobile_app_old_phone") is None
    assert hass_api.devices.mobile_app_by_device_id(device.id) is None


def test_discover_devices_skips_service_devices(hass: HomeAssistant) -> None:
    """Issue #377: alexa_devices registers a service device per Amazon account, with no model or
    serial number, which send_sound can't target"""
    from homeassistant.helpers.device_registry import DeviceEntryType

    hass_api = HomeAssistantAPI(hass)
    echo = register_device(hass_api, domain="alexa_devices", domain_id="G090L91173660T4R", model="Echo Dot")
    account = register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="alexa_devices",
        domain_id="amzn1_account_service_device",
    )
    dev_reg = hass_api.device_registry()
    assert echo and account and dev_reg
    dev_reg.async_update_device(account.id, entry_type=DeviceEntryType.SERVICE)

    devices = hass_api.devices.discover_devices(
        "alexa_devices", device_model_select=SelectionRule({"exclude": ["Speaker Group"]})
    )
    assert [d.device_id for d in devices] == [echo.id]


def test_device_unavailable(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    echo = register_device(hass_api, domain="alexa_devices", domain_id="G090L91173660T4R")
    ent_reg = hass_api.entity_registry()
    assert echo and ent_reg
    assert not hass_api.devices.device_unavailable(echo.id)  # no entities, so nothing to say it's unavailable
    assert not hass_api.devices.device_unavailable("nosuchdevice")

    entity_ids = [
        ent_reg.async_get_or_create(domain, "alexa_devices", f"G090L91173660T4R-{domain}", device_id=echo.id).entity_id
        for domain in ("switch", "sensor", "notify")
    ]
    ent_reg.async_get_or_create("binary_sensor", "alexa_devices", "G090L91173660T4R-no-state", device_id=echo.id)
    for entity_id in entity_ids:
        set_state(hass_api, entity_id, "unavailable")
    assert hass_api.devices.device_unavailable(echo.id)  # the entity with no state doesn't count

    set_state(hass_api, entity_ids[0], "off")
    assert not hass_api.devices.device_unavailable(echo.id)


def test_discover_delivery_targets(mock_hass_api: HomeAssistantAPI) -> None:
    dev: TrackedDeviceDetails = Mock(spec=TrackedDeviceDetails, device_id="11112222ffffeeee00009999ddddcccc")
    mock_hass_api.devices.discover_devices.return_value = [dev]  # type: ignore[attr-defined]
    options = {CONF_DEVICE_DOMAIN: ["unit_testing"], CONF_DEVICE_DISCOVERY: True}

    target = discover_delivery_targets(mock_hass_api, "devicey", options, None)
    assert target is not None
    assert target.device_ids == [dev.device_id]

    # nothing looked for with discovery off
    assert discover_delivery_targets(mock_hass_api, "devicey", {**options, CONF_DEVICE_DISCOVERY: False}, None) is None
