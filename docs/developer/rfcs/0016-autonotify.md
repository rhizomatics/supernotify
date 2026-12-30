# RFC 0016 - AutoNotify

| Raised | Status | Closed | Implementation |
|---|---|---|---|
|  | Draft |  |  |

## Motivation

Supernotify began as YAML only, optimized for maximum flexibility and power, to solve all the complex needs of original developer, plus the feature requests and support calls in subsequent years.

It has pivoted since 2.0.0 to be more open to non technical developers, however it can still be overwhelming with the options and config. There's an underlying tension between a product that maximizes no-touch simplicity and one that retains full-on tinkering complexity.

## Solution

Supernotify remains as is, with the YAML config a feature not a bug.

It also products a Python library, published to PyPi albeit not much use outside of Home Assistant.

A new Marketplace integration, provisionally called "AutoNotify" imports the supernotify library but exposes no YAML and has a documentation site entirely legacy and YAML free and oriented to fire-and-forget usage with agentic config, benefiting from the existing and in-flight automatic convenience - implicit targets, deliveries, auto discovered transports and people, AI tasks for routing and content.

The documentation would reuse content from Supernotify, presumably using front matter tagging to distinguish - or perhaps vice versa, since Supernotify is a superset.

Camera and Appliance AutoNotify will work with either Supernotify or AutoNotify.

The key features are:

- Install from Marketplace and do nothing other than start using `supernotify.notify` action in automations
  - Immediately means messages go out to discovered mobile devices without having to list them in every action
- Easy glide slope to more control by adding Recipients in UI, or playing with the Transport options.
- Use the new Presets, Rules, Target Groups and AI features as they're introduced in Supernotify
- Offer a config migration path where needed to Supernotify
  - Still have to change all `autonotify.notify` to `supernotify.notify` however, need a better approach for that
- Maintains compatibility so that Supernotify Cards can easily adapt
- Co-exists with Supernotify
  - Archives to its own directory, however if user changes this to same directory as Supernotify everything works fine
- Slimmed down `notify` action

What it doesn't do that still needs Supernotify:

- Generic Transport (the 'Transport Factory')
- Chime Transport
  - Replaced by a Chime Notify Entity builder, which does job of current chime alias, see [RFC0023](./0023-chimes.md)
- All of the currently non-migrated YAML including Scenarios, Deliveries, Camera
- Drops, or at least doesn't expose, everything currently deprecated in Supernotify

## Phasing

### 1 - Implicit Only

Early version that offers only the existing Supernotify configflow enabled features, once the Presets work has been done, so that the Delivery concept isn't taken into the new offering only to be later deprecated.

### 2 - Rules and Groups

!!! note
    Rules are replaced by scenario helpers, from a separate integration, in [RFC0022](./0022-scenario-helpers.md). That leaves presets and groups here.

Extend with Rules. Treat auto notify as primary vehicle for these, also available in Supernotify due to sharing.

## Alternatives

### Flip the Dependency

AutoNotify is the core without scenario, delivery, YAML and produces a library imported by Supernotify.

Higher startup cost, potentially simpler long term. Delivery class is going to be almost impossible to remove from a common core.

### One Product, Simple and Advanced Mode

One integration, with "simple" docs and an advanced toggle that hides the YAML-only features, instead of a separate AutoNotify importing a PyPI library.

This avoids:

- two integrations and release trains to maintain
- Migration issues if users have to rewrite `autonotify.notify` to `supernotify.notify` on migration
- archive directories having to "co-exist"
- Camera and Appliance AutoNotify working with either domain

With one integration and a toggle, "migrating" is flipping the toggle, and your front-matter idea still produces the YAML-free docs site.
