![Supernotify](https://supernotify.rhizomatics.org.uk/dev/assets/images/dark_icon.png){ align=left }

# Supernotify - Unified Notifications for Home Assistant

[![Rhizomatics Open Source](https://img.shields.io/badge/rhizomatics%20open%20source-lightseagreen)](https://github.com/rhizomatics) [![managed by hq](https://raw.githubusercontent.com/rhizomatics/hq/main/assets/badge-managed-by-hq.svg)](https://hq.rhizomatics.org.uk/) [![Home Assistant Marketplace][marketplacebadge]][marketplace] [![Quality scale: Platinum (self-assessed)](https://img.shields.io/badge/quality%20scale-platinum%20(self--assessed)-e5e4e2)](https://github.com/rhizomatics/supernotify/blob/main/custom_components/supernotify/quality_scale.yaml)

<!-- ha-marketplace:exclude-start -->
![py3.14](https://img.shields.io/badge/Python-3.14-blue)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/rhizomatics/supernotify)
![Coverage](https://raw.githubusercontent.com/rhizomatics/supernotify/refs/heads/badges/badges/coverage.svg)
![Tests](https://raw.githubusercontent.com/rhizomatics/supernotify/refs/heads/badges/badges/tests.svg)
[![Github Deploy](https://github.com/rhizomatics/supernotify/actions/workflows/deploy.yml/badge.svg?branch=main)](https://github.com/rhizomatics/supernotify/actions/workflows/deploy.yml)
[![CodeQL](https://github.com/rhizomatics/supernotify/actions/workflows/github-code-scanning/codeql/badge.svg)](https://github.com/rhizomatics/supernotify/actions/workflows/github-code-scanning/codeql)
[![Dependabot Updates](https://github.com/rhizomatics/supernotify/actions/workflows/dependabot/dependabot-updates/badge.svg)](https://github.com/rhizomatics/supernotify/actions/workflows/dependabot/dependabot-updates)
<!-- ha-marketplace:exclude-end -->

<!-- ha-marketplace:exclude-start -->
 <a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=rhizomatics&repository=supernotify&category=integration" target="_blank" rel="noopener noreferrer">
     <img src="https://my.home-assistant.io/badges/marketplace_repository.svg" alt="Open in the Home Assistant Marketplace">
   </a>
<!-- ha-marketplace:exclude-end -->
<br/>
<br/>
<br/>

**Unified Notifications for Home Assistant**

!!! tip inline end "Recipes"
    Get started quickly, or get inspired, with one of the [notification recipes](https://supernotify.rhizomatics.org.uk/latest/recipes/), try making
    [Alexa whisper low priority notifications](https://supernotify.rhizomatics.org.uk/latest/recipes/alexa_whisper/), set off [sirens for critical alerts](https://supernotify.rhizomatics.org.uk/latest/recipes/all_sirens_go/), make the [Frigate blueprint send e-mail with attached images](https://supernotify.rhizomatics.org.uk/latest/recipes/frigate_emails/), [move and zoom a camera](https://supernotify.rhizomatics.org.uk/latest/recipes/move_a_camera_for_snapshot/) to take a snapshot or even have [spooky notifications on Halloween](https://supernotify.rhizomatics.org.uk/latest/recipes/seasonal_greetings/).

A **unified notification interface** on top of HomeAssistant's `notify` platform, to greatly simplify notifying via multiple channels just the way you need it, including conditional notifications, voice announcements, mobile actions, camera snapshots, chimes, template based HTML emails, spooky Hallowe'en announcements and more.

The goal - to make the **simplest possible notification** do as **many notifications as you need** with a **single call**, with  **no code**, **minimal configuration** and no need to understand the many quirks of different notification integrations.

**No YAML is required** to get started and easily have [mobile push notifications to all your Home Assistant users](https://supernotify.rhizomatics.org.uk/latest/recipes/simple_mobile_push/), camera snapshots attached to e-mails, [Frigate blueprint notifications sent to email](https://supernotify.rhizomatics.org.uk/latest/recipes/frigate_emails/), add a [Dashboard](https://supernotify.rhizomatics.org.uk/latest/configuration/dashboard/) and cut out duplicate notifications.

Avoid even setting up automations using [Appliance Auto Notify](https://appliance-autonotify.rhizomatics.org.uk/) and [Camera Auto Notify](https://camera-autonotify.rhizomatics.org.uk/) including "live" activities on Apple and Android devices.

Use the [Supernotify Cards](https://github.com/lollox80/supernotify-cards) for elegant [dashboard](https://supernotify.rhizomatics.org.uk/latest/configuration/dashboard/) integration, such as these usage statistics below. And with advanced YAML configuration, the possibilities are endless.

![Usage statistics card from the companion Supernotify Cards](https://supernotify.rhizomatics.org.uk/latest/assets/images/supernotify_stats_card.png){width=300, align=right}

This keeps automations, scripts, AppDaemon apps etc simple and easy to maintain, with all the detail and rules managed all in one place, with lots of support to make even complicated preferences easy to manage. The smallest notification possible - only a message defined - can be enough to trigger everything you need to keep everyone informed. Change e-mail addresses in one place, and let Supernotify handle finding which Mobile Apps to use.

![Example Notification Action](https://supernotify.rhizomatics.org.uk/dev/assets/images/notification.png){width=500}

## Distribution

Supernotify is a custom component available from the [Home Assistant Marketplace](https://www.home-assistant.io/integrations/marketplace), or the [Home Assistant Community Store](https://hacs.xyz) (**HACS**) before Home Assistant 2026.11. It's free and open sourced under the [Apache 2.0 license](https://www.apache.org/licenses/LICENSE-2.0).

## Documentation

All you need to get running quickly is at [Quick Start](https://supernotify.rhizomatics.org.uk/latest/quick_start/).

To learn more of what it can do for you, check the [core concepts](https://supernotify.rhizomatics.org.uk/latest/quick_start/basic_concepts/), and the available [transport adaptors](https://supernotify.rhizomatics.org.uk/transports/). [Notifying](https://supernotify.rhizomatics.org.uk/usage/notifying/) shows how to call Supernotify from automations or the Developer Tools action page.

There are lots of [recipes](https://supernotify.rhizomatics.org.uk/recipes/) with sample config snippets to give you some more ideas, or browse by [tags](https://supernotify.rhizomatics.org.uk/tags/).

Translations for the Home Assistant UI are available for Dutch, English, French, German, Hindi, Italian, Japanese, Polish, Portuguese, Simplified Mandarin and Spanish.

## Features

* One Action -> Multiple Notifications
    * Remove repetitive config and code from automations
    * Adaptors automatically tune notification data for each integration
    * For example, use with a [Frigate Blueprint](https://github.com/SgtBatten/HA_blueprints) to get camera snapshots by e-mail instead of, or as well as, mobile notifications. See the [Frigate Recipe](https://supernotify.rhizomatics.org.uk/recipes/frigate_emails/) for more info.
* Automated set-up
    * Delivery configuration auto-discovered, including for Alexa Devices, Mobile Push, Email (SMTP).
    * Mobile Apps automatically discovered, including Manufacturer and Model of the phone, which can be used to customize delivery
    * Alexa Devices for sending chime noises automatically discovered from Home Assistant
* Go beyond `notify` integrations
    * Chimes, sirens, SMS, TTS, Alexa Announcements and Sounds, API calls, MQTT devices, Gotify, ntfy, LaMetric, Pushover, Telegram
    * All the standard `notify` and  `notify.group` implementations available, including the modern `NotifyEntity` based ones
    * Greatly simplified use of Mobile Push notifications, e.g. for iPhone
    * Standard HomeAssistant behaviour, including data templating and `notify.group`
* Conditional Notifications
    * Using standard Home Assistant `conditions`
    * Extra condition variables added, including message and priority
    * Combine with occupancy detection to easily tune notifications based on who is in, message priority, even the content of the message
* **Scenarios** for simple concise configuration
    * Package up common chunks of config and conditional logic
    * Have them applied on-demand in actions (`red_alert`,`nerdy`) or automatically based on conditions (`everyone_home_day`,`frigate_person`).
    * See the [Alexa Whispering](https://supernotify.rhizomatics.org.uk/recipes/alexa_whisper/), [Home Alone](https://supernotify.rhizomatics.org.uk/recipes/home_alone/) and [Bedtime](https://supernotify.rhizomatics.org.uk/recipes/bedtime/) for simple to use examples.
* Unified Person model
    * Currently missing from Home Assistant.
    * Define an email, SMS number or mobile device, and then use the `person` entity in notification actions, Supernotify works out which attribute to use where
    * People are auto-configured along with their mobile apps based on existing Home Assistant configuration
    * See [People](https://supernotify.rhizomatics.org.uk/configuration/people/) for more info
* Easy **HTML email templates**
    * Standard HomeAssistant Jinja2, defined in YAML config, action calls or as stand-alone files in the `config` directory
    * Default general template supplied
* **Home Assistant App**
    * [Supernotify Cards](https://github.com/lollox80/supernotify-cards) has cards for controlling deliveries, sending out messages, testing configuration and more
    * Voice Assist and chat integration for Nabu Casa and AI agents, to send, snooze or explain notifications
* **Mobile Actions**
    * Set up a single set of consistent mobile actions across multiple notifications and reuse across many notifications
    * Include *snoozing* actions to silence based on criteria
* Flexible **Image Snapshots**
    * Supports cameras, MQTT Images and image URLs.
    * Reposition cameras to PTZ presets before and after a snapshot is taken, including special support for Frigate PTZ presets
    * See the [Multimedia](https://supernotify.rhizomatics.org.uk/configuration/multimedia/) documentation for more information.
* **Duplicate Notification** Suppression
    * Tune how long to wait before re-allowing
    *  Can be combined with snoozing for specific people or transports
* Notification **Archival** and **Debug Support**
    * Optionally archive notifications to file system and/or MQTT topic
    * Full support for Home Assistant [Context](https://data.home-assistant.io/docs/context/) so notification actions can be traced back to source automations
    * Includes full debug information, including occupancy assumptions, delivery and target selections
    * HomeAssistant Actions ( previously known as services ) to pull back live configuration or last known notification details. See [Actions](https://supernotify.rhizomatics.org.uk/latest/usage/actions/)
    * Deliveries, Transports, Recipients and Scenarios exposed as entities, and can be examined and switched on/off via the Home Assistant UI

## YAML Only for Advanced Use

Presently Supernotify supports standard Home Assistant UI based config for the basic setup, and [YAML configuration](https://supernotify.rhizomatics.org.uk/configuration/yaml/) for advanced features. YAML will be preserved for ease of working with larger rule bases.

A lot can be done with the simple non-YAML configuration, including automation of mobile push setup. See the [recipes](https://supernotify.rhizomatics.org.uk/latest/recipes/) in the documentation, and this mobile push example:

```yaml title="With zero YAML all UI config"
  - action: supernotify.notify
    data:
        message: Hello! Testing this new Supernotify thing sending to everyone's mobile apps
```

## Migrating from pre-v2.0.0 Installation

`2.0.0` of SuperNotify moved to a native Home Assistant UI configuration ('ConfigFlow'). If you have an existing simple configuration, everything will be migrated for you and there will be no YAML needed.

A *Repair* will be raised to move any advanced configuration (deliveries, scenarios, cameras, persons, actions etc) to a new `supernotify:` section, which can be a `supernotify.yaml` file with an `include` statement to your `configuration.yaml` or however you choose to organize your configuration. Nothing will be deleted or commented out, so remove the old config when you are comfortable the new version is working for you, and this will also clear up warnings from the log about the older notification service.

An alternative `supernotify.notify` action is now available that is much easier to configure from automations, and works identically to the existing actions.

## Known Limitations

- **Links** can be configured but not currently used.
- YAML still required for Scenario, Action and additional custom Delivery
- Versions of Home Assistant more than 6 major releases ( usually 6 months ) aren't tested against Supernotify
  - From version v2.22.0, Home Assistant 2026.8 is the oldest supported, since recipients' devices need the way it links devices
  - Until version v2.13.2 in October 2026, it was tested on all development and release builds against Python 3.13 and Home Assistant 2026.2.3 (the last to support v3.13 only)
  - This was dropped when Home Assistant 2026.10 was released on 7-Oct-2026, so Python 3.13 and the older versions of Home Assistant no longer have support assured by running the 2000+ tests of the test suite.


##  Rhizomatics Open Source for Home Assistant

### Home Assistant Marketplace
- [Appliance AutoNotify](https://appliance-autonotify.rhizomatics.org.uk) - Live activities on your phone for dishwashers, robot vacuums, power monitors etc with no config, no YAML, no blueprints, no automations.
- [Auto Arm](https://autoarm.rhizomatics.org.uk) - Automatically arm and disarm Home Assistant alarm control panels using physical buttons, presence, calendars, sun and more. Integrates with Frigate profiles.
- [Camera AutoNotify](https://camera-autonotify.rhizomatics.org.uk) - Instant notifications for Frigate (and other camera systems coming) with no config, no blueprints, no YAML, no automations.
- [Remote Logger](https://remote-logger.rhizomatics.org.uk) - OpenTelemetry (OTLP) and Syslog event capture for Home Assistant


### Python / Docker

- [Anpr2MQTT](https://anpr2mqtt.rhizomatics.org.uk) - Integrate with ANPR/ALPR licence plate cameras via file system (NAS/FTP) to MQTT with optional image analysis and UK DVLA integration.
- [Homeassistant REPL](https://homeassistant-repl.rhizomatics.org.uk) - Python REPL for Home Assistant development and data exploration.
- [Updates2MQTT](https://updates2mqtt.rhizomatics.org.uk) - Automatically notify via MQTT on Docker image updates, with advanced handling to extract versions and release notes from images, and option to remotely pull and restart containers from Home Assistant. Also available on [PyPI](https://pypi.org/project/updates2mqtt/)

[marketplace]: https://www.home-assistant.io/integrations/marketplace
[marketplacebadge]: https://img.shields.io/badge/Home%20Assistant-Marketplace-blue.svg
