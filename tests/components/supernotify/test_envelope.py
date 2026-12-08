import time
import types
from unittest.mock import MagicMock, patch

from homeassistant.util.ulid import ulid_to_bytes
from jinja2 import TemplateError

from custom_components.supernotify.const import CONF_TRANSPORT
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.model import DeliveryCustomization, MessageOnlyPolicy, TargetRequired
from custom_components.supernotify.notification import Notification

from .hass_setup_lib import TestingContext


async def test_simple_core_action_data() -> None:
    context = TestingContext()
    await context.test_initialize()

    envelope = Envelope(
        context.delivery("notify_entity"),
        notification=Notification(
            context,
            message="Hello Test",
            action_data={"key1": "value1"},
        ),
    )
    assert envelope.core_action_data() == {"message": "Hello Test"}


async def test_timestamp_core_action_data() -> None:
    context = TestingContext()
    await context.test_initialize()

    envelope = Envelope(
        context.delivery("notify_entity"),
        notification=Notification(context, message="Hello Test"),
        data={"timestamp": "%Y"},
    )
    assert envelope.core_action_data() == {"message": f"Hello Test [{time.strftime('%Y', time.localtime())}]"}


async def test_equality() -> None:
    context = TestingContext()
    await context.test_initialize()
    notification = Notification(context, message="Hello Test")
    assert Envelope(context.delivery("notify_entity"), notification=notification) == Envelope(
        context.delivery("notify_entity"), notification=notification
    )
    assert Envelope(context.delivery("notify_entity"), notification=notification) != Envelope(
        context.delivery("notify_entity"), notification=notification, data={"extra": "data"}
    )
    assert Envelope(context.delivery("notify_entity"), notification=notification) != Envelope(
        context.delivery("notify_entity"), notification=Notification(context, message="Hello Test")
    )


async def test_repr() -> None:
    context = TestingContext()
    await context.test_initialize()
    notification = Notification(context, message="Hello Test")
    envelope = Envelope(context.delivery("notify_entity"), notification=notification)
    assert repr(envelope) == "Envelope(message=Hello Test,title=None,delivery=notify_entity)"


async def test_message_usage() -> None:
    ctx = TestingContext(deliveries={"push": {CONF_TRANSPORT: "notify_entity"}})
    await ctx.test_initialize()
    delivery = ctx.delivery("push")

    uut = Envelope(delivery, Notification(ctx, "testing 123", title="the big title"))
    assert uut._compute_message() == "testing 123"
    assert uut._compute_title() == "the big title"

    delivery.options["message_usage"] = MessageOnlyPolicy.USE_TITLE
    uut = Envelope(delivery, Notification(ctx, "testing 123", title="the big title"))
    assert uut._compute_message() == "the big title"
    assert uut._compute_title() is None

    delivery.options["message_usage"] = MessageOnlyPolicy.USE_TITLE
    uut = Envelope(delivery, Notification(ctx, "testing 123"))
    assert uut._compute_message() == "testing 123"
    assert uut._compute_title() is None

    delivery.options["message_usage"] = MessageOnlyPolicy.COMBINE_TITLE
    uut = Envelope(delivery, Notification(ctx, "testing 123", title="the big title"))
    assert uut._compute_message() == "the big title testing 123"
    assert uut._compute_title() is None

    delivery.options["message_usage"] = MessageOnlyPolicy.COMBINE_TITLE
    uut = Envelope(delivery, Notification(ctx, "testing 123"))
    assert uut._compute_message() == "testing 123"
    assert uut._compute_title() is None


async def test_envelope_without_notification() -> None:
    context = TestingContext()
    await context.test_initialize()
    delivery = context.delivery("notify_entity")
    # no notification branch sets empty _enabled_scenarios and a ULID id of its own
    uut = Envelope(delivery)
    assert uut._enabled_scenarios == {}
    assert ulid_to_bytes(uut.id)
    assert uut.message is None
    assert uut.notification_id is None


async def test_core_action_data_no_message_no_force() -> None:
    context = TestingContext()
    await context.test_initialize()
    # Lines 129-130: message is None and force_message=False => no message key
    uut = Envelope(context.delivery("notify_entity"))
    data = uut.core_action_data(force_message=False)
    assert "message" not in data


async def test_grab_image_without_notification() -> None:
    context = TestingContext()
    await context.test_initialize()
    # Line 165: grab_image returns None when no notification
    uut = Envelope(context.delivery("notify_entity"))
    result = await uut.grab_image()
    assert result is None


async def test_customize_data_empty_input_short_circuits() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(context.delivery("notify_entity"))
    assert uut.customize_data({}) == {}


async def test_core_action_data_no_message_with_force() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(context.delivery("notify_entity"))
    data = uut.core_action_data(force_message=True)
    assert data["message"] == ""


async def test_contents_excludes_target_when_never_required() -> None:
    context = TestingContext()
    await context.test_initialize()
    delivery = context.delivery("notify_entity")
    delivery.target_required = TargetRequired.NEVER
    uut = Envelope(delivery, Notification(context, message="hello there"))
    assert "target" not in uut.contents(minimal=True)


async def test_eq_against_non_envelope_and_none() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(context.delivery("notify_entity"), Notification(context, message="hello there"))
    none_value = None
    assert uut != none_value
    assert uut != "not an envelope"


async def test_compute_message_renders_template_string() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="{{ 1 + 1 }}"),
        context=context,
    )
    assert uut.message == "2"


async def test_compute_message_template_render_exception_keeps_raw_message() -> None:
    context = TestingContext()
    await context.test_initialize()
    with patch.object(context.hass_api, "template", side_effect=Exception("boom")):
        uut = Envelope(
            context.delivery("notify_entity"),
            Notification(context, message="{{ 1 + 1 }}"),
            context=context,
        )
    assert uut.message == "{{ 1 + 1 }}"


async def test_render_scenario_templates_missing_condition_variables_defaults_to_empty() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        context=context,
    )
    uut.condition_variables = None  # type: ignore[assignment]  # ty: ignore[invalid-assignment]
    fake_scenario = types.SimpleNamespace(
        delivery_config=lambda _name: DeliveryCustomization({
            "data": {"message_template": "{{ notification_message }} EXTRA"}
        })
    )
    uut._enabled_scenarios = {"fake": fake_scenario}  # type: ignore[dict-item]  # ty: ignore[invalid-assignment]

    result = uut._render_scenario_templates("hello there", "message_template", "notification_message")
    assert result == "hello there EXTRA"


async def test_render_scenario_templates_template_error_is_caught() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        context=context,
    )
    fake_scenario = types.SimpleNamespace(
        delivery_config=lambda _name: DeliveryCustomization({"data": {"message_template": "{{ broken"}})
    )
    uut._enabled_scenarios = {"fake": fake_scenario}  # type: ignore[dict-item]  # ty: ignore[invalid-assignment]
    broken_template = MagicMock()
    broken_template.async_render.side_effect = TemplateError("bad template")

    with patch.object(context.hass_api, "template", return_value=broken_template):
        result = uut._render_scenario_templates("hello there", "message_template", "notification_message")

    assert result == "hello there"
    assert uut.error_count == 1


async def test_resolve_data_templates_renders_template_values() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        context=context,
    )
    resolved = uut._resolve_data_templates({"greeting": "{{ 1 + 1 }}", "plain": "unchanged"})
    assert resolved["greeting"] == "2"
    assert resolved["greeting_template"] == "{{ 1 + 1 }}"
    assert resolved["plain"] == "unchanged"


async def test_resolve_data_templates_keeps_raw_value_on_render_exception() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        context=context,
    )
    with patch.object(context.hass_api, "template", side_effect=Exception("boom")):
        resolved = uut._resolve_data_templates({"greeting": "{{ 1 + 1 }}"})
    assert resolved["greeting"] == "{{ 1 + 1 }}"
    assert "greeting_template" not in resolved


async def test_envelope_data_templates_rendered_before_transport() -> None:
    """Regression test for #64: scenario/delivery `data` templates (e.g. a
    scenario-driven alexa_announce volume) must be resolved on envelope.data
    itself - what transports actually read - not only in the archive copy."""
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        data={"volume": "{{ 1 + 1 }}", "plain": "unchanged"},
        context=context,
    )
    assert uut.data["volume"] == "2"
    assert uut.data["plain"] == "unchanged"
    # transport payloads must not be polluted with debug breadcrumbs
    assert "volume_template" not in uut.data


async def test_envelope_data_template_render_exception_keeps_raw_value() -> None:
    context = TestingContext()
    await context.test_initialize()
    with patch.object(context.hass_api, "template", side_effect=Exception("boom")):
        uut = Envelope(
            context.delivery("notify_entity"),
            Notification(context, message="hello there"),
            data={"volume": "{{ 1 + 1 }}"},
            context=context,
        )
    assert uut.data["volume"] == "{{ 1 + 1 }}"


async def test_envelope_contents_still_shows_raw_template_breadcrumb() -> None:
    """contents() (archive/diagnostics) should still show the raw template
    alongside the resolved value, even though envelope.data itself is now
    pre-resolved for the transport call."""
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        data={"volume": "{{ 1 + 1 }}"},
        context=context,
    )
    contents = uut.contents(minimal=False)
    assert contents["data"]["volume"] == "2"
    assert contents["data"]["volume_template"] == "{{ 1 + 1 }}"


async def test_envelope_data_leaves_scenario_template_directives_unrendered() -> None:
    """message_template/title_template are directives consumed separately by
    _render_scenario_templates() with its own chained render context - they
    must not be re-rendered here against the wrong (stale) context."""
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        data={"message_template": "{{ notification_message }} EXTRA", "title_template": "{{ notification_title }}"},
        context=context,
    )
    assert uut.data["message_template"] == "{{ notification_message }} EXTRA"
    assert uut.data["title_template"] == "{{ notification_title }}"


async def test_envelope_data_without_context_left_unrendered() -> None:
    """No template.hass_api context available (no `context=` passed): data is
    left as-is rather than raising, matching pre-existing behaviour for
    message/title rendering."""
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there"),
        data={"volume": "{{ 1 + 1 }}"},
    )
    assert uut.data["volume"] == "{{ 1 + 1 }}"


async def test_spoken_message_only_replaces_message_for_spoken_transports() -> None:
    ctx = TestingContext(deliveries={"voice": {CONF_TRANSPORT: "tts"}, "push": {CONF_TRANSPORT: "notify_entity"}})
    await ctx.test_initialize()
    notification = Notification(ctx, "text message", action_data={"spoken_message": "say this"})

    assert Envelope(ctx.delivery("voice"), notification)._compute_message() == "say this"
    assert Envelope(ctx.delivery("push"), notification)._compute_message() == "text message"
    assert notification.extra_data == {}


async def test_spoken_message_in_envelope_data_wins_and_is_not_passed_on() -> None:
    """Handled like message_html: popped from the envelope's data, so per delivery/target/scenario data
    can override the notification's, and it never reaches the transport's pass-through data"""
    ctx = TestingContext(deliveries={"voice": {CONF_TRANSPORT: "tts"}})
    await ctx.test_initialize()
    notification = Notification(ctx, "text message", action_data={"spoken_message": "from notification"})

    uut = Envelope(ctx.delivery("voice"), notification, data={"spoken_message": "from data", "other": 1})

    assert uut.spoken_message == "from data"
    assert uut._compute_message() == "from data"
    assert uut.data == {"other": 1}


async def test_spoken_message_only_in_archived_envelope_for_spoken_transports() -> None:
    ctx = TestingContext(deliveries={"voice": {CONF_TRANSPORT: "tts"}, "push": {CONF_TRANSPORT: "notify_entity"}})
    await ctx.test_initialize()
    notification = Notification(ctx, "text message", action_data={"spoken_message": "say this"})

    assert Envelope(ctx.delivery("voice"), notification).contents()["spoken_message"] == "say this"
    assert "spoken_message" not in Envelope(ctx.delivery("push"), notification).contents()


async def test_force_resend_defaults_from_notification_and_data_overrides_it() -> None:
    """Handled like message_html: popped from the envelope's data, so it never reaches the transport's
    pass-through data, and per delivery/target/scenario data can override the notification's"""
    ctx = TestingContext(deliveries={"push": {CONF_TRANSPORT: "notify_entity"}})
    await ctx.test_initialize()

    assert Envelope(ctx.delivery("push"), Notification(ctx, "m")).force_resend is False
    assert (
        Envelope(ctx.delivery("push"), Notification(ctx, "m", action_data={"force_resend": True})).force_resend is True
    )

    uut = Envelope(ctx.delivery("push"), Notification(ctx, "m"), data={"force_resend": True, "other": 1})
    assert uut.force_resend is True
    assert uut.data == {"other": 1}
    assert "force_resend" not in uut.contents()


async def test_content_key_is_a_short_digest_of_the_content() -> None:
    context = TestingContext()
    await context.test_initialize()
    delivery = context.delivery("notify_entity")

    def key(message: str) -> str:
        return Envelope(delivery, notification=Notification(context, message=message)).content_key()

    assert len(key("Hello Test")) == 16
    int(key("Hello Test"), 16)
    # same content gives the same key, even from a different notification; different content doesn't
    assert key("Hello Test") == key("Hello Test")
    assert key("Hello Test") != key("Hello Other")


async def test_message_usage_title_fallback_only_for_message_only_transport() -> None:
    ctx = TestingContext(deliveries={"push": {CONF_TRANSPORT: "notify_entity"}, "speak": {CONF_TRANSPORT: "tts"}})
    await ctx.test_initialize()

    # a transport with its own title keeps an empty message, as email would have a title and empty body
    uut = Envelope(ctx.delivery("push"), Notification(ctx, "", title="the big title"))
    assert not uut._compute_message()
    assert uut._compute_title() == "the big title"

    # a message-only transport falls back to the title
    uut = Envelope(ctx.delivery("speak"), Notification(ctx, "", title="the big title"))
    assert uut._compute_message() == "the big title"

    uut = Envelope(ctx.delivery("speak"), Notification(ctx, "testing 123", title="the big title"))
    assert uut._compute_message() == "testing 123"

    ctx.delivery("speak").options["message_usage"] = MessageOnlyPolicy.MESSAGE_ONLY
    uut = Envelope(ctx.delivery("speak"), Notification(ctx, "", title="the big title"))
    assert not uut._compute_message()


async def test_message_usage_combine_title_without_message() -> None:
    ctx = TestingContext(deliveries={"push": {CONF_TRANSPORT: "notify_entity"}})
    await ctx.test_initialize()
    delivery = ctx.delivery("push")
    delivery.options["message_usage"] = MessageOnlyPolicy.COMBINE_TITLE

    uut = Envelope(delivery, Notification(ctx, title="Dinner"))
    assert uut._compute_message() == "Dinner"
    assert uut._compute_title() is None


async def test_caller_message_template_rendered_where_switched_on() -> None:
    context = TestingContext()
    await context.test_initialize()
    uut = Envelope(context.delivery("notify_entity"), Notification(context, message="{{ 1 + 1 }}"), context=context)
    assert uut.message == "2"


async def test_caller_message_template_left_alone_where_switched_off() -> None:
    """Text passed on from outside Home Assistant can't have a template in it rendered"""
    context = TestingContext()
    await context.test_initialize()
    context.caller_templates = False
    uut = Envelope(context.delivery("notify_entity"), Notification(context, message="{{ 1 + 1 }}"), context=context)
    assert uut.message == "{{ 1 + 1 }}"


async def test_configured_message_template_rendered_with_caller_templates_off() -> None:
    context = TestingContext(deliveries={"fixed": {CONF_TRANSPORT: "persistent", "message": "{{ 1 + 1 }}"}})
    await context.test_initialize()
    context.caller_templates = False
    uut = Envelope(context.delivery("fixed"), Notification(context, message="{{ 3 + 3 }}"), context=context)
    assert uut.message == "2"


async def test_only_configured_data_templates_rendered_with_caller_templates_off() -> None:
    context = TestingContext()
    await context.test_initialize()
    context.caller_templates = False
    uut = Envelope(
        context.delivery("notify_entity"),
        Notification(context, message="hello there", action_data={"data": {"from_call": "{{ 1 + 1 }}"}}),
        # as put together by Notification.generate_envelopes(), the call's data over the configuration's
        data={"configured": "{{ 2 + 2 }}", "from_call": "{{ 1 + 1 }}"},
        context=context,
    )
    assert str(uut.data["configured"]) == "4"
    assert uut.data["from_call"] == "{{ 1 + 1 }}"
    assert uut.contents()["data"]["from_call"] == "{{ 1 + 1 }}"
