# RFC0018 - Shared Library

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-12-13 | Idea |  |  |

## Summary

Release Supernotify as a pypi module, to be imported by Camera or Appliance Autonotify.

## Motivation

 Aim would be that autonotify integrations would be fully working without installing a new integration, however if someone did install it, they'd pick up the settings and archive already as defaulted by the first of appliance an/camera an/sn to run.

 So an Autnotify user would only need Supernotify if they wanted to add recipients, tune transports or do fancy yaml things.

 ## Concerns

 - Cooldowns on pypi slowing down releases
 - Different integrations are at different versions and conflict over supernotify version
