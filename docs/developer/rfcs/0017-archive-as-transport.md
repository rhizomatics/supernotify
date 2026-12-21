# RFC 0017 - Archive As Transport

| Raised | Status | Closed | Implementation |
|---|---|---|---|
|  | Draft |  |  |

## Motivation

A user may not want low priority notifications to bother their phones or voice assistants, but not lose them altogether.

Archive sort of does this job functionally, but the UX is not aimed at this use case.

## Solution

Present message store as a transport option. Users can opt into the store for only some messages, or continue to archive all.

Maintain support for Supernotify Cards, with set of actions also supporting users own cases.


## UI

The primary interface is the Home Assistant Activity and History views (or the state history of any entity, e.g. the automation that raised the notification), so users can track the message and see it in a polished non-JSON form.

The full featured interface is Supernotify Cards, presuming it can be kept compatible with both offerings.

The Tools | Actions page can be used to search or retrieve individual messages, with a json/yaml display

## Other Needs

Supernotify recently started indexing the archive for faster working with Supernotify Cards. This indexing shouldn't assume Supernotify the only thing writing in - it could be an Autonotify (RFC0016) as well in a transitonal state (if decided as an edge case this could just be a warning on the docs)
