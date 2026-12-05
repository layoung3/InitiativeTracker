# CP15-R1 — existing hub release 0.1.7 preparation

**Preparation only.** This checkpoint stacks on the accepted PR #21, preserves
PRs #15/#17/#21, and authorizes no merge, tag, live migration, SSH action,
component replacement, DNS edit, service restart or deployment. Keep the
working 0.1.6 hub and satellite operational until separate owner decisions.

## 1. Immutable source and candidate package

Use the final reviewed CP15-R1 commit and successful exact-head workflow
receipts. The source version is 0.1.7; never relabel a 0.1.6 package. N9 CI
builds the self-contained linux-arm64 package with the canonical PowerShell
Build/Test/Stage scripts and retains the manifest, package, source commit,
and their SHA-256 receipt. The native ARM64 runner also downloads and executes
that exact archive (not only a separate native publish), verifies version,
health, repeat startup, source and hashes. All existing suites are required. No hosted release publication is implied by a CI artifact.
After separately approved stacked merges, verify the final merged tree matches
the qualified candidate and rebuild/requalify the actual release commit.
Use [hub-release.md](hub-release.md) for the graphical installer contract,
including the root-controlled bare incoming manifest, no fresh installer.

## 2. Existing component transition

The exact N9 launcher hash eaa45101302625ac63da42f3da1e35e19798bae7f6aff9cd2fefdfce1335f67a
is preserved in the shipped master history and is the only additional
recognized predecessor for the exact HTTPS launcher successor
2f9e67527368d568adee1bccab9bc3b5ac101a8998e604989f2e318eb14983b9.
The installer/checker hashes are already unchanged. The existing component
upgrader retains its original/current-only rules for every other component
and every other transition. The disposable fixture tests the exact old bytes,
apply, no state change, and rollback. No integrity bypass or arbitrary override.

Use [EXISTING-HUB-UPGRADE.md](../../hub-updater/EXISTING-HUB-UPGRADE.md) to
export/verify the reviewed root-controlled six-entry bundle, inspect the
actual account and zero-argument sudo policy, back up, and separately approve
apply. Keep desktop/updater activity paused and retain a local recovery path.
Do not run the installer as a diagnostic. The upgrader does not install
kiosk.py or kiosk.json; the next stage is deliberately separate. Complete
component-only rollback before any application/config transition if needed:
the component helper refuses a changed current link or config/autostart.

## 3. Hub-only DNS preflight (no network changes yet)

Use the established [private resolution plan](../https/private-name-resolution.md).
Record the existing full hub GUID from healthy /system/health and approved
canonical hostname locally (not in a public issue). Verify the certificate and
correct identity with normal curl certificate checks and explicit IPv4/IPv6
loopback resolution. No -k, public A/AAAA record, router/Cloudflare change or
new certificate is required when existing infrastructure passes.

Inspect actual NetworkManager shared dnsmasq invocation, effective config and
all imported config/hosts sources. Confirm no-hosts, no additional hosts
imports/duplicate records, and a single exact reachable private address.
Confirm real attached hotspot clients receive only the expected private A/AAAA
answers, never loopback. If the AP is inactive, do not activate it without
separate approval; defer the hosts edit until effective isolation is verified
or a separately reviewed isolation procedure is approved. Check remote
LAN clients using their intended resolver, not the hub's loopback mapping.

Export the two reviewed kiosk files from the exact approved source on a
workstation (git archive, not mutable branch contents); record archive SHA-256
and both file hashes. Transfer to an unused private directory on the hub,
verify receipt hashes, regular files and no links before extraction/use.
The ordinary desktop account invokes the helper as follows, substituting
the actual approved host/GUID and source helper hash:

    /usr/bin/python3 -I existing_hub_kiosk.py hosts-plan --host "$HOST" --hub-id "$HUB_ID"

This prints the exact two loopback entries and owned markers, refuses an
existing alias, and does not edit anything. After explicit hosts approval,
take a private root-only backup of the exact /etc/hosts bytes, metadata and
hash; use sudoedit /etc/hosts to append only the emitted marked block.
Verify diff against the backup (only the block added), normal getent returns
only loopback, normal certificate-valid HTTPS health returns the same hub ID,
both loopback IP families work, and remote hotspot/LAN resolver results are
unchanged. If any result is wrong, remove only the owned block using sudoedit,
preserve unrelated changes, and reverify the original baseline. Never distribute
this loopback block to another device. No firewall or shared DNS service edit
is part of this procedure.

## 4. Missing kiosk helper/config (no supervisor migration)

Preserve the existing direct Labwc launcher line, existing user and exact
Chromium profile. The provisioner is for the observed absent helper/config
layout only; it refuses existing files, unsafe paths, wrong owner/modes,
unverified source and unexpected launcher hash. Run it as the actual desktop
account, never root. With the same variables and reviewed helper hash:

    /usr/bin/python3 -I existing_hub_kiosk.py inspect --host "$HOST" --hub-id "$HUB_ID" --helper-sha256 "$HELPER_SHA"

Record the absence receipt privately before separately approving install. After
the component upgrade and hostname validation, with desktop/updater activity
quiescent:

    /usr/bin/python3 -I existing_hub_kiosk.py install --host "$HOST" --hub-id "$HUB_ID" --helper-sha256 "$HELPER_SHA"

The exact selector must return the canonical HTTPS Setup URL using normal TLS,
loopback-only DNS and the expected hub identity before files are created.
The only two targets are the existing desktop user's
.local/lib/initiativetracker-hub/kiosk.py (0755) and
.config/initiativetracker-hub/kiosk.json (0600). The app, profiles, autostart,
certificate files, updater, service, network and satellite remain untouched.
After install, run only the read-only selector:

    /usr/bin/python3 -I "$HOME/.local/lib/initiativetracker-hub/kiosk.py" --hub-target "$HOME/.config/initiativetracker-hub/kiosk.json"

Expected canonical HTTPS /setup. Startup failure falls back to local HTTP without
secure approval authority. Direct launch does not implement the optional
continuous supervisor: a TLS outage after Chromium opens can require local
operator relaunch. Do not add supervisor/autostart changes in this checkpoint.

To undo the two newly provisioned files only, with the recorded absence receipt,
same source/hash/host/GUID and separately approved quiescent maintenance:

    /usr/bin/python3 -I existing_hub_kiosk.py remove --host "$HOST" --hub-id "$HUB_ID" --helper-sha256 "$HELPER_SHA"

Both installed bytes/modes/owners must match before removing either. Changed
files or partial interruption require local review, not forced overwrite.
Remove the owned hosts block separately if authorized. Preserve existing
Chromium cookies and application data.

## 5. Migration and rollback

The current 0.1.6 PresentationAssets schema gains the single additive
20261205033000_AddPlayerHpPrivacy migration; existing characters default to
shared HP and their actual values remain intact. Extended disposable tests
exercise both prior 0.1.5 and actual 0.1.6 schema checkpoints with stored
identity, player, character, display, keys and (0.1.6) presentation assets.
Verify first-start migration, repeat start, setting HP privacy, and full
checkpoint restore without running Down. The existing updater's disposable
rollback/fence checks must also pass. These fixtures do not certify live data.

Before actual application update follow [hub-release.md section 5](hub-release.md#5-record-the-current-release-and-take-a-consistent-private-backup)
and [migration-rollback.md](../https/migration-rollback.md). Pause game and all
writers, take a private stopped-app full backup of /var/lib/initiativetracker
and /etc/initiativetracker plus service drop-ins; retain old release path,
manifest receipt, current migration list, and separate private desktop/TLS
receipts. Verify hash, inspect and extract only to disposable private storage,
verify database integrity and test restore with no live access. Retain offline
copy. No old app against newer database and no EF Down. Restoring secure state
requires the guarded updater's revocation fence; an unfenced manual restore
must not start with restored secure authorization. Explicit production migration
and deployment approval must precede the graphical updater prompt.

## 6. Go/no-go

The final independent review, exact-head CI, release artifact receipt, actual
hub/remote DNS isolation, component inspection, backup/restore, approvals and
real physical test remain mandatory. Test DM, player, display approval,
remembered display, live combat/HP privacy, satellite reconnect and touchscreen.
Existing satellite may retain legacy origin until a separate verified migration.
No cold boot, application activation or physical acceptance has occurred merely
by publishing this branch. If time or any gate is inadequate, leave healthy
0.1.6 in place for game day. Never weaken TLS, hash checks or rollback fencing.
