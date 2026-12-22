# Plugin Release Notification Plan

Status: working document. Decisions are separated into approved and pending items.

## Decision workflow

Decisions are discussed one at a time. After the user answers, the corresponding
item is moved from the pending list to the approved list, and the Russian and
English documents are updated together. Until an item is approved, its detailed
description below is a proposal rather than a specification.

## Approved decisions

**A1. Goal.** When a new release appears in `xabber-plugins`, administrators of
the corresponding Xabber Server must receive a notification available in
Xabber Web.

**A2. Version rules.** Versions use the numeric calendar-based formats `YY.MM`
and `YY.MM.N`, where `N` is the sequence number of an additional release in the
same month. The implementation must reuse
`xabber_server_panel.utils.check_versions` to determine whether a new version is
higher than the installed version.

**A3. Release eligibility.** A notification is created only for a release with `verified=True` whose version is strictly higher than the installed module version according to `check_versions` and which is compatible with both the current Xabber Server Panel version and the current XMPP Server version. No notification is sent for an equal or lower version, or when either compatibility check fails.

**A4. Polling and built-in cron job.** The panel discovers releases by polling. The check is implemented as the `sync_plugins_versions` management command and registered as a `CronJob` with `type="built_in_job"`, managed through the existing cron-job UI. A migration creates it with `active=False`, and the UI must not allow deleting it. It follows the common built-in-job lifecycle: `activate_base_cronjobs` activates it together with every other `built_in_job`, without a special exclusion. Its schedule is `*/15 * * * *` (every 15 minutes).

**A5. Notification scope and track priority.** Notifications are sent only for updates to already installed modules. The `paid` track has priority. If the installed module is `paid`, only newer `paid` releases are considered and newer `free` releases are ignored. If the installed module is `free`, select an eligible newer `paid` release first; when none exists, select an eligible newer `free` release. The selected release must still satisfy A3: `verified=True`, strictly newer than the installed version, and compatible with the current panel and XMPP server versions.

**A6. Plugin API contract.** Do not create a separate release feed. Use the existing `GET /api/v1/plugins/` endpoint and extend it with independent optional release filters: `name`, `verified`, `track`, `xabber_server_version`, `xmpp_server_version`, and `xabber_server_panel_version`. The `name` filter is optional: when omitted, the API returns the complete list of matching plugins; when supplied, it limits the result to that plugin. Apply all filters directly to the `Release` queryset before selecting results. After filtering, return the highest numeric calendar version separately for every matching track.

When `name`, `track`, or a version filter is omitted, do not apply that restriction. When `verified` is omitted, preserve the current `verified=True` behavior. Keep the existing URL and XML response format unchanged for backward compatibility. `sync_plugins_versions` requests the complete matching plugin list without `name`, matches it against installed modules, and performs the final version comparison with `check_versions`.

**A7. Panel ownership.** All version-synchronization logic, the `sync_plugins_versions` management command, state models, and notification preparation belong in `xabber_server_panel/base_modules/modules`. The `xabber_web` module does not own this logic and is only an XMPP client in which the message is displayed.

**A8. Schedule and first run.** Run the built-in `sync_plugins_versions` job on `*/15 * * * *`, every 15 minutes. Do not create an artificial first-run baseline: the first run immediately creates notifications for currently eligible updates to installed modules. The API returns only the highest eligible version of each track, while A3 rejects equal and lower versions.

**A9. Recipients.** Send notifications only to users with `is_admin=True` and `status="ACTIVE"` whose `expires` value is either null or in the future. Administrators with `BLOCKED`, `BANNED`, or `EXPIRED` status, and accounts whose `expires` time has already passed, do not receive notifications. Check `expires` while creating per-recipient delivery records instead of relying only on timely status updates.

**A10. Delivery channel.** Send a regular XMPP message with `ejabberdctl send_message`, invoked by `sync_plugins_versions` from Python through `subprocess`. Do not use the standard `mod_http_api` or custom `mod_panel` for notification delivery. Pass subprocess arguments as a list without `shell=True`; approve the exact timeout and error handling separately.

**A11. Sender identity.** Use the administrator virtual host as a domain-only sender JID; for example, send to `admin@example.com` from `example.com`. Do not create a service XMPP user. Before completing the implementation, integration-test online delivery, offline delivery, and Xabber Web rendering of a domain-only-JID conversation. If Xabber Web or server routing does not handle it correctly, choose a different sender strategy in a separate decision.

**A12. Message content.** Send the notification in English. Subject: `Plugin update available`. The body contains the module `display_name`, installed version and track, available version and track, and an instruction to open Xabber Server Panel -> Modules. Do not include the release description or a panel URL.

**A13. Delivery records and retries.** Create one `PluginReleaseNotification` per recipient with `plugin_name`, `version`, `track`, `recipient_jid`, `status`, `attempts`, `last_error`, `created`, and `sent_at`, with `UNIQUE(plugin_name, version, track, recipient_jid)`. New records start as `pending`. An `ejabberdctl` exit code of zero marks a record `sent`. On failure, save `last_error`, increment `attempts`, and retry on the next cron run. After the fifth failed attempt, leave the record `failed` and stop automatic retries. A new release creates new per-recipient records. Do not track client delivery receipts or read state.

**A14. Notification settings.** Do not add separate notification settings. Global enablement is controlled only by the `active` field of the built-in `sync_plugins_versions` cron job in the existing UI. The first version has no per-administrator preferences and no separate test-send button. A5 already excludes notifications about new, uninstalled plugins.

**A15. Concurrent-run protection.** Give `sync_plugins_versions` its own non-blocking file lock through `fcntl`, independent of the global `CRONTAB_LOCK_JOBS` setting. If a previous command instance is still running, a new instance exits safely without API requests, record creation, or message delivery. Do not change other cron-job behavior. Store the lock file under the system temporary directory with a stable name specific to `sync_plugins_versions`.

**A16. Timeouts.** Use the existing `HTTP_REQUEST_TIMEOUT=10` seconds for `/api/v1/plugins/`. Give every `ejabberdctl send_message` subprocess a 10-second timeout. A subprocess timeout counts as a failed attempt: increment `attempts`, save a short error, and retry after 15 minutes under A13. An API timeout or other API error stops discovery without creating new `PluginReleaseNotification` records, but the command still processes existing local `pending` and retryable `failed` records.

**A17. Logging.** Use the existing `logs/django.log` and its current shared Django-log rotation. Do not create `plugin_updates.log` or a dedicated INFO logger. Do not log routine successful runs. Log temporary API or delivery failures before the fifth attempt at `WARNING`, and the final fifth failure at `ERROR`. Error context may contain `plugin_name`, `version`, `track`, `recipient_jid`, attempt number, exit code, and stderr. Truncate stderr and `last_error` to 2000 characters. Never log access tokens, refresh tokens, licence keys, HTTP headers, or the full XMPP message body.

## Pending decisions

None. All decisions in the current plan are approved.

## Document maintenance

This is the English, AI-oriented version of the plan. The Russian working
version is stored in `RELEASE_NOTIFICATION_PLAN.txt`. Whenever the design is
changed, both files must be updated in the same change and remain semantically
equivalent.

## 1. Goal

When a release is published in `xabber-plugins`, the administrators of the
corresponding Xabber Server should receive a notification in Xabber Web.

Xabber Web does not provide a separate backend notification channel. It is an
XMPP client, so the notification should be sent as a regular XMPP message to
each administrator's JID. This also makes the message available in the user's
other Xabber clients.

The bundled ejabberd already exposes this command:

```text
ejabberdctl send_message type from to subject body
```

The standard XMPP offline-message mechanism should make the message available
after an offline administrator reconnects.

## 2. Recommended architecture

Use polling from every panel instead of pushing webhooks from `xabber-plugins`. The check runs through the built-in, UI-managed `sync_plugins_versions` cron job. During installation, `activate_base_cronjobs` enables it together with the other built-in jobs.

```text
xabber-plugins
    -> a verified release is published
    -> the release appears in the API catalogue

each xabber-server-panel, every 5-15 minutes
    -> fetches new compatible releases
    -> compares them with local state
    -> identifies available updates
    -> loads its administrators
    -> sends an XMPP message to each administrator
    -> persists each delivery result
```

Reasons to prefer polling:

- Panels may be deployed behind NAT or a firewall.
- `xabber-plugins` does not know the addresses of all installed panels.
- No panel registry or webhook-secret lifecycle is required.
- Temporary panel downtime does not lose an event.
- The panel already has a cron subsystem.
- Each panel can filter against its own panel and XMPP versions.

Polling introduces a delay of several minutes. If immediate delivery is later
required, the system will need panel-instance registration, an event queue,
signed webhook requests, and a retry policy.

## 3. Changes in `xabber-plugins`

Do not add a separate release feed. Extend the existing `/api/v1/plugins/` endpoint with independent optional filters: `name`, `verified`, `track`, `xabber_server_version`, `xmpp_server_version`, and `xabber_server_panel_version`.

Apply the filters directly to `Release` before selecting releases for the response. After filtering, select the highest numeric calendar version separately for each matching track. `name` remains optional, and omitting it returns every matching plugin. If `verified` is omitted, preserve the current `verified=True` default. Keep the URL and XML response format unchanged.

The `sync_plugins_versions` command fetches the complete list without a `name` filter, matches results against installed modules, and uses `check_versions` for the final notification decision.

## 4. Changes in `xabber-server-panel`

Place this logic in `xabber_server_panel/base_modules/modules`, not in `xabber_web`. It belongs to the module catalogue, panel, and XMPP server; Xabber Web is only one client that displays the resulting message.

Required components:

1. A management command, for example:

   ```shell
   python manage.py sync_plugins_versions
   ```

2. A built-in cron job, for example:

   ```text
   */15 * * * *
   ```

3. Local processed-version state and per-recipient delivery records.

Possible delivery model:

```text
PluginReleaseNotification
- release_id
- plugin_name
- version
- track
- recipient_jid
- status: pending/sent/failed
- attempts (maximum 5)
- last_error
- created
- sent_at

UNIQUE(plugin_name, version, track, recipient_jid)
```

A single global latest-version marker is not sufficient for delivery. If delivery
succeeds for three administrators and fails for a fourth, the system must retry
only the fourth recipient without duplicating the other messages.

Command algorithm:

1. Fetch the complete matching release list from `/api/v1/plugins/` without a `name` filter.
2. Match results against installed modules.
3. Apply compatibility, `check_versions`, and track-priority rules.
4. Create missing per-recipient delivery records for selected versions and administrators.
5. Call `ejabberdctl send_message` for every `pending` or retryable `failed` record.
6. On success, set `status=sent` and `sent_at`.
7. On failure, save `last_error` and increment `attempts`.
8. Retry unsuccessful deliveries during later runs while `attempts < 5`. After the fifth failure, leave the record `failed` without further automatic retries.

Uniqueness across `plugin_name`, `version`, `track`, and `recipient_jid` prevents duplicate notifications on every poll. Unsent records remain in the local queue.

Select administrators with `is_admin=True` and `status="ACTIVE"`, additionally keeping only accounts whose `expires` value is null or in the future. The destination JID is available as `user.full_jid`.

## 5. Message sender

Use the recipient administrator virtual host as a domain-only sender JID. For example, send a notification to `admin@example.com` from `example.com`. Do not create a user account for this JID.

Integration-test online delivery, offline delivery, and Xabber Web rendering. If a domain-only JID is not handled correctly, select an alternative sender in a separate decision.

## 6. Notification content

Subject:

```text
Plugin update available
```

Body:

```text
Xabber Web has a new compatible release.

Installed: 26.11.3 (free)
Available: 26.12.1 (paid)

Open Xabber Server Panel -> Modules to review and install the update.
```

The display name, installed version and track, and available version and track are dynamic. Do not include the release description or panel URL.

## 7. Which releases should trigger notifications

The recommended baseline is to notify only about releases that:

- are published (`verified=True`);
- are compatible with the current panel and XMPP server versions;
- belong to an already installed module;
- have a version higher than the installed version;
- are available for the installed module's `free` or `paid` track.

New, not-yet-installed plugins do not create notifications. Notifications apply only to updates of installed modules and use the approved `paid`-track priority.

Background checks for paid releases must not request or persist a new licence
key. At notification time it is enough to determine that an update exists for
the installed track. Access is checked again before download.

## 8. Reliability and security

The implementation should include:

- a command-specific non-blocking `fcntl` lock;
- a 10-second HTTP timeout and 10-second subprocess timeout;
- no artificial first-run baseline: immediately notify about currently eligible updates;
- uniqueness by publication event and recipient JID;
- retries after temporary failures;
- either a maximum attempt count or increasing retry intervals;
- correct handling of API errors and possible response pagination;
- persistence of the local queue before delivery;
- bounded and safely handled release text;
- logging without JWTs, refresh tokens, or licence keys;
- use of the cron job `active` field as the only global enablement control;
- temporary and final failure logging in the existing `logs/django.log`, without a dedicated INFO log;
- truncation of stderr and `last_error` to 2000 characters;
- no logging of tokens, licence keys, HTTP headers, or the full message body.

## 9. Current recommendation

Extend the existing `/api/v1/plugins/` endpoint with independent release filters. Add the `sync_plugins_versions` management command, a local per-recipient delivery queue, and regular XMPP message delivery through `ejabberdctl send_message` to `xabber-server-panel`.

This design keeps coupling between the two projects low, works for panels with
no public inbound address, and does not lose events when a panel or its XMPP
server is temporarily unavailable.


## 10. Implementation and validation status (2026-11-30)

The plan is implemented on the panel branch `feature/sync-plugin-versions` and the plugin catalog branch `feature/plugin-release-api-filters`.

Implemented:

- independent optional API filters, including `verified`, `track`, `panel_version`, and `xmpp_version`; `name` may be omitted to retrieve all matching plugins;
- numeric calendar-version comparison and latest-release selection per track;
- a persistent per-recipient queue with deduplication, a five-attempt limit, and stored errors;
- update selection for installed modules only, with paid-track priority;
- domain-only sender delivery through `ejabberdctl send_message`;
- the `sync_plugins_versions` management command with a non-blocking `fcntl` lock;
- a built-in `*/15 * * * *` cron job that is disabled by default and enabled by the common `activate_base_cronjobs` action.

Integration validation confirmed that:

- the verified and compatibility filters exclude ineligible releases;
- a paid release takes priority over a newer free release and repeated polling does not create duplicates;
- online delivery works;
- an offline message is persisted in MAM with `example.com` as its sender;
- Xabber Web renders the domain-only sender correctly, as manually confirmed;
- the temporary test user, queue record, and MAM data were removed after validation.

Final automated validation passed 29 panel tests and 5 `xabber-plugins` tests. Django system checks found no errors in either project, and there are no unrecorded migrations for the changed `modules` and `crontab` applications.
