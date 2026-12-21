# RFC 0012: Prompted Notifications

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-11-08 | Draft |  |  |

2026-11-08 · Jey Burrows

Use the built-in Home Assistant GenAI integrations to generate notification content or delivery method from prompts.

## Actions

Offer a `content_prompt` and a `delivery_prompt` as top level fields:

```yaml
action: supernotify.notify
data:
  message: Something went off in the basement
  delivery_prompt: Send this to mobile devices, with email as a back up for anyone who doesn't have one. Make it high priority if nobody home
```

```yaml
action: supernotify.notify
data:
  content_prompt: Create a detailed description of what happened to trigger this, and a separate concise spoken description
```

Implementation requires a set of inputs, outputs and guard rails defined in [RFC0013 - Rules](./0013-rules.md).
