from __future__ import annotations

import importlib
import importlib.util
from contextlib import ExitStack
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

from homeassistant.setup import async_setup_component

from tests.components.supernotify.ha_testing import MockConfigEntry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def smtp_config_flow() -> bool:
    """Whether the installed HA version sets up smtp notify from a config entry (and so a
    direct SMTP connection can be reused from it), rather than as a legacy discovered notify
    platform with no config entry to reuse."""
    return importlib.util.find_spec("homeassistant.components.smtp.config_flow") is not None


async def setup_smtp(hass: HomeAssistant, extra_config: dict | None = None) -> None:
    connection = {
        "name": "mailservice",
        "server": "localhost",
        "encryption": "none",
        "sender": "hass@localhost.org",
        "recipient": ["tester@localhost.org"],
    }
    if extra_config:
        assert await async_setup_component(hass, next(iter(extra_config)), extra_config)

    with ExitStack() as stack:
        if smtp_config_flow():
            # a config entry as the UI makes it, since HA 2027.1 no longer imports one from YAML
            stack.enter_context(patch("homeassistant.components.smtp.helpers.SmtpClient.connect"))
            # HA >= 2026.10: setting up the config entry connects using aiosmtplib
            if hasattr(importlib.import_module("homeassistant.components.smtp"), "SMTP"):
                stack.enter_context(patch("homeassistant.components.smtp.SMTP.__aenter__", AsyncMock()))
                stack.enter_context(patch("homeassistant.components.smtp.SMTP.__aexit__", AsyncMock()))
            entry = MockConfigEntry(
                domain="smtp",
                title="mailservice",
                data={**connection, "port": 587, "verify_ssl": True},
                subentries_data=[
                    {
                        "subentry_type": "recipient",
                        "title": "tester@localhost.org",
                        "unique_id": "tester@localhost.org",
                        "data": {},
                    }
                ],
            )
            entry.add_to_hass(hass)
            assert await hass.config_entries.async_setup(entry.entry_id)
        else:
            # older HA: smtp notify is a legacy discovered notify platform
            stack.enter_context(
                patch("homeassistant.components.smtp.notify.MailNotificationService.connection_is_valid")
            )
            assert await async_setup_component(hass, "notify", {"notify": [{"platform": "smtp", **connection}]})
        await hass.async_block_till_done()
    await hass.async_block_till_done()
