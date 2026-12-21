# RFC 0015 - Config Doctor

| Raised | Status | Closed | Implementation |
|---|---|---|---|
|  | Draft |  |  |

Add a button, assist sentences and action for a quick way to diagnose config issues or suggest improvements.

- Cover everything a repair would cover, even previously skipped repairs
- Do as much as possible in procedural code
- Offer as option configuration of a HA LLM entity, and use that with 1 or more crafted prompts to evaluate config
- Things to look for
  - Default suppress configs with unanticipated gaps in scenarios ( could suggest an explicit scenario for the gaps, so that easier to identify why rejected )
  - Issues in archived notifications, including undelivered messages, esp if higher priority or perhaps could be suppressed at source
  - Archive not configured
  - Housekeeping not configured
  - Unused new featured that would simplify the config
  - Automations that are more complex than required and could benefit from supernotify features
