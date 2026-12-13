# Graper Discord live worker source snapshot

This snapshot is the running Windows companion worker, not collaboration/graper_runtime/receiver.py (legacy finite inbox prototype).
Existing operator-side Discord credentials, local worker dependencies and quota probe are required; they are not included. Install or validate these separately.
Run the watchdog task registration script within the live directory only, against the existing scheduled task. It preserves the existing logon/periodic triggers, adds the registered network-connected event, and exports the previous task XML to temporary storage.
Transport uses Discord REST polling (not Gateway). Only guild text channels with effective view/send/history qualify; direct-pair exclusions still apply.
Peer discussion may not dispatch owner commands or use tools; model and Discord writes are checked by the existing quota guards.


### Charlie report path

A plain, direct mention from the verified Beta account in the team hub requesting a thesis outline or progress is a report request, not a peer debate. Charlie sends the latest locally prepared report from its fixed, uncommitted state path, provided the file is less than 24 hours old and passes length and content checks. If absent, it sends an honest no-current-report receipt. The route keeps the same identity, ACL, quota, opt-out, deduplication, and receipt checks. It grants no command execution and does not claim research has occurred based on the chat request. Do not commit snapshots, auth material, or state.
