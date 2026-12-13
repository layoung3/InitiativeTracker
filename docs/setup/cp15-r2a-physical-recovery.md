# CP15-R2A — physical recovery foundation (draft)

Baseline: master 43aea98541f65eb5ef987af9e4b7ef6f502f9e35; tracking issue #23.
This is an incremental source-only checkpoint, not production commissioning.
Keep the existing 0.1.7 hub, satellite, network profiles, certificates, browser
profiles and data intact. Do not install a candidate archive on the live Pi.

## Observed source boundaries

- The existing Setup network readout has no mutation handlers; it cannot recover
  connectivity when a remote DM browser is unavailable. Existing root controllers
  already provide gated, independently timed hotspot entry and saved Wi-Fi return.
- Legacy HTTP cannot provide canonical HTTPS physical authorization. The new
  local controls are separately opted in and use actual trusted physical ingress,
  exact Origin and normal Razor antiforgery. No role cookie, forwarding header,
  or local HTTP fallback is sufficient. The root bridge is unchanged.
- The shared layout previously omitted Hub Setup navigation for a local DM.
  The corrected local navigation is available on pages using that layout.
  This cannot fix Chromium's own error page or prove the reported 404's cause.
- The current broker discards controller status output; the first local screen
  shows the active connection and offers explicit confirmation. A command
  response is not evidence that a remote client can connect. Expiry still belongs
  to the independent timers, not to the browser. Pending-state detail, immediate
  cancellation and safe saved-network-to-saved-network transitions require further
  work. Existing provisioner writes must be reviewed against its sandbox and
  credential validation before exposing a new local credential-entry surface.

## First increment: app-served physical controls

Tracker:PhysicalNetworkCommandsEnabled defaults to false and additionally
requires Tracker:NetworkCommandsEnabled. Only separately approved commissioning
may enable it. Local HTTP is still read-only; no secure or network privileges are
added to a remote DM, player or display. Four fixed actions use existing broker
handlers: begin-hotspot, confirm-hotspot, begin-return, confirm-return. Saved
profile selection is validated by UUID in the page and again by the controllers.
The page has explicit refresh and Home links; it never automatically switches.
The existing remote DM network UI and satellite code are unchanged.

This increment does not solve app/TLS/browser outages by itself. A candidate
must not be enabled on the production appliance before independent recovery is
available and the complete hardware acceptance passes.

## Independent desktop recovery architecture (review required)

Use a local native control surface independent of Chromium and Kestrel, with an
always reachable Home/Recovery action above the kiosk, including while Chromium
shows an error. Verify the actual Raspberry Pi OS Labwc/Wayland compositor
surface and touchscreen/soft keyboard before selecting a GUI dependency. Do not
rely on browser JavaScript, debugging ports, a remote web route, a keyboard
shortcut, or the app's health endpoint as the only way to reach recovery.

The existing optional supervisor is a useful process owner, but current direct
launch is not supervised and the supervisor cannot detect all renderer failures.
Keep the first updater-before-browser launch, then resume the same existing
profile without rerunning the updater on recovery. No TLS/sandbox bypass,
concurrent browsers on the profile or forced restart during a transient glitch.
A native Home action must stop/reopen the owned browser and validate its local
target; while unavailable show native status and retry. A sustained failure must
not strand an operator behind an unavailable web page.

For native network actions prefer a separate Unix socket with a root-owned
selected-console-UID policy, kernel peer credential checks and a narrow action
protocol, reusing existing root controllers/gates and recovery timers. The app
service UID must not be admitted to that native authority. Review installation
and rollback of that socket, units and any dependencies independently; no
general sudo, shell, generic command parameters, or world-accessible control
endpoint. Credential entry must remain local, never in argv/logs, and must not
overwrite existing profiles. Do not confirm or cancel someone else's transition
implicitly. Reconcile controller locks/journals and target/deadline state before
extending commands; keep automatic rollback independent of all UI processes.
Expose useful pending state and remaining time without exposing secrets.

## Qualification

Run the existing full .NET and Python suites and new physical route tests with
real Linux HTTPS ingress (the test fixture alone is not kernel-provenance proof).
Use actual published-app browser navigation and native ARM64 candidate evidence.
Test approved and disabled paths, legacy HTTP, remote including spoofed
headers, bad Origin, missing antiforgery, wrong UUID, controller refusal,
pending/expired transitions, replay and interruption. Ensure no controller call
on rejected requests. Review new network/desktop privileges before deployment.

On a disposable/approved Pi: touchscreen-only Home from every page and native
error surface; browser crash, failed route, app outage, TLS failure, boot/reboot;
saved Wi-Fi and hotspot transitions including expiry, local confirmation,
cancellation and failure; add Wi-Fi with soft keyboard; recover without any
remote client or keyboard. Retain data, profiles and network credentials.
R2B portable HTTPS and R2C invitation/onboarding are separate, still blocked on
actual mobile and venue acceptance. No automatic DNS or universal external
router compatibility is claimed here.

## Release status

Incomplete source increment, intentionally not ready to merge/deploy. No
version bump or production update publication. No native broker or desktop
permission change has been commissioned.

## Native broker proof of concept

`pi-network/physical_console_recovery.py` is a separate socket-activated candidate. It is intentionally not installed, invoked, or enabled by any production recipe. Its protocol admits only the explicit root-owned selected desktop UID, rejects the application service UID, and accepts bounded, fixed controller actions. Status and saved profile listing are read-only; confirmation distinguishes an expired return rollback from an actual confirmation. Six isolated Python tests passed under root and an ordinary Linux account, including actual local Unix socket peer credentials. Controller calls are mocked; no physical networking was exercised. The proof of concept does not yet supply the native touchscreen menu, socket/unit provisioning, full policy-path tests, cross-controller atomic transition locking, exact transition identity binding for confirmation/cancellation, or credential entry. These remain mandatory before enabling native authority. Do not install the proof of concept in its present form.

Local environment: Python 3.13.5. .NET SDK absent and direct GitHub checkout unavailable due DNS/network restriction. C# tests are authored but not locally executed. Existing CI may qualify software independently; retain exact-head results and all hardware gates.

## Continuation: draft compatibility and independent Home shell

The first draft compiled in CI. Installer, Windows and documentation workflows
passed. Linux integrated application and HTTPS foundation suites each reported
291 passed, 3 skipped, 1 failed (the existing local-DM navigation expectation).
The actual private-443 kernel smoke passed, but the browser suite reported
16/17 passing: the read-only network screen's original navigation label,
heading and single Home link must remain compatible when controls are disabled.

This continuation retains the old default navigation contract and adds a
separate enabled/disabled local-versus-remote DM regression test. The new
physical Home shortcut for DM is gated by the explicitly enabled recovery
service and real physical HTTPS, not the DM role alone.

The existing restricted bridge now requires an explicit controller confirmation
marker, rather than only a successful subprocess exit. In particular, an expired
saved-Wi-Fi return may roll back and exit zero; that must never be reported as
confirmation. No controller commands, gates, socket permissions or root
authority have been expanded by this change.

The source-only `scripts/installation/physical_recovery_shell.py` prototype
owns its browser process and exposes a native Wayland overlay Home/Recover
button, including when the browser is on an error page. The GTK3 layer-shell
surface is a candidate for the existing Labwc desktop, not a verified Pi UI.
It uses existing trusted local readiness probes and the same Chromium profile.
It runs the existing updater check once before the first browser, never
interrupts the updater for a Home request, tolerates short probe failures,
and can recover from sustained app or TLS failure without a certificate bypass.
The separate native status reader is read-only, uses a fixed Unix socket with
root peer validation, and cannot submit network mutations. It does not depend
on Kestrel, DNS, a web URL or browser scripts. The socket has NOT been installed
or commissioned; status gracefully reports unavailable until that work exists.

Optional prototype dependency to review: Debian 13 python3-gi, GTK3 and
gir1.2-gtklayershell-0.1 (Debian package documentation:
https://packages.debian.org/trixie/gir1.2-gtklayershell-0.1).
Do not install dependencies or replace live autostart from this draft. The
prototype requires an ordinary desktop account and explicit prototype flag.
It must not run alongside the old direct launcher. The actual touchscreen
overlay geometry, keyboard input, lifecycle on desktop logout, updater crash
recovery, process ownership after restart, and dependency availability remain
unqualified. A later guarded component migration must verify and replace only
approved exact files and preserve rollback receipts and browser profile.

Local disposable verification (Python 3.13.5): all six new recovery-shell
lifecycle tests and all five web bridge tests pass. Git blob hashes match the
locally tested four files. These are mocked process/controller tests, not a
native compositor, socket-server commissioning or physical network test.
The .NET SDK and direct checkout remain unavailable locally; use existing
exact-head CI for the application and browser qualification. Retain prior
failure evidence; do not weaken the default regression tests.

Still required for R2A: complete independent console broker deployment design
and tests, cross-controller transition locking and identity-bound confirm/cancel,
credential-entry and disconnected/saved-network recovery, native touch and
compositor integration, guarded existing-hub migration and rollback. The new
web controls remain disabled by default and the native prototype remains
uncommissioned. No R2B/R2C release or live update is authorized.

## Second increment — transition identity and cancellation

The controller and return worker now acquire the existing control and return
journal locks in the same order used by boot fallback. New hotspot switches
refuse a pending saved-Wi-Fi return; the return controller retains its existing
recovery-journal guard. The native protocol requires an exact pending transition
UUID for confirmation or cancellation; it rechecks that UUID in the controller
under the locks. New saved-Wi-Fi return journals have a UUID and durable directory
synchronization. Older pending return journals without a UUID are not assigned a
fabricated identity: the existing timer/legacy recovery path remains available.
Saved-network confirmation now checks the active wlan0 UUID and completed device
activation, not merely a matching display name.

Explicit cancellation fences recovery before attempting rollback, allowing
the existing independent timer to retry a failed recovery. Native saved-Wi-Fi
return no longer invokes the legacy implicit hotspot-confirmation handoff.
The legacy web command protocol remains compatible and still requires its
existing gates; it has not yet gained per-transition identity. These changes
serialize the two controllers and boot fallback, not every possible
NetworkManager actor. Existing independent tools and remaining controller
coordination require review before enabling native mutation.

Eight new controller tests cover stale confirmation/cancellation, cancellation
fencing and retry, exact active UUID, legacy journal compatibility, conflicting
pending journals and common lock order. The native protocol tests add matching
and stale identity cases. This is a source increment pending exact-head
qualification, not a commissioned native broker or deployable Pi update.
The desktop shell still exposes only Home and read-only status; native action
buttons, credential entry, socket/unit provisioning, disconnected recovery,
component upgrade/rollback and actual touchscreen qualification remain open.

## Third increment — native touchscreen transition menu

Owner WSL qualification of the preceding exact commit
`e9f6068bfaee1e085f2ff2b19cedd8788d754952`: all 211 network tests and all
six recovery-shell lifecycle tests passed (Python 3.14.4; .NET SDK 10.0.115).
The recovery failure printed by the cancellation test is an expected mock.

The optional native menu displays the active network, pending transition
state and confirmation deadline. It allows selecting saved Wi-Fi by UUID,
requesting a hotspot switch, and confirming or cancelling an identified
pending transition. An operator must explicitly review and apply an operation.
The menu re-reads state before sending a command, refuses changed selections
and does not automatically repeat an unacknowledged operation. The controller
remains responsible for deadline enforcement and authoritative identity
validation. The shell retains the default read-only prototype; native controls
require the separate prototype flag and a separately commissioned broker.
Mutation is serialized with the owned browser/update lifecycle and refused
while its update checker is running.

Seven isolated menu tests and seven shell tests passed in the development
container; all four tested file hashes are verified against their Git blobs.
GTK/Wayland rendering, physical touch, real broker access, and service and
component installation are not qualified by these tests. No production service
or network was modified. Disconnected recovery, Wi-Fi credential entry, guarded
broker and desktop provisioning, actual hardware acceptance, and subsequent
portable HTTPS/player onboarding remain open. Keep the PR draft.

## Fourth increment — disconnected hotspot recovery

A separate native recovery operation is available when the hub has no active
Wi-Fi connection. It uses the existing live-switch gate and common controller
lock order, refuses pending transitions, selects the unique commissioned AP by
UUID, and verifies its interface, AP mode, shared IPv4 address and disabled IPv6.
It rechecks NetworkManager's fully disconnected state immediately before
requesting activation, then verifies the active profile and device state before
acknowledging success. It does not edit connection profiles, invent a previous
connection, or write a normal switch/return journal. The operator must explicitly
review and apply it; no automatic retry is added.

The native menu offers this action only on disconnected status. Existing
automatic boot fallback and supervised saved-Wi-Fi return are retained. A
connection still being established is refused by the controller. Independent
NetworkManager actors are not serialized by these controller locks; actual radio
and competing-autoconnect behavior must be tested on a disposable Pi.

Added six disconnected controller fixtures, a broker test and a menu test.
Exact-head CI and owner WSL tests are required before acceptance. No controller,
broker, service or profile was changed on a physical hub. Native credential
entry and guarded component installation remain unfinished. Keep this draft.

## Fifth increment — native credential staging and touch entry

The draft native menu can add a WPA-Personal Wi-Fi network while the private
hotspot is active and its supervised transitions have finished. A local touch
keypad provides lowercase, uppercase, digits, printable ASCII punctuation,
spaces, backspace and clear. The password field is masked. Cancel and submission
clear the displayed form. The keypad does not require an external keyboard.
No credential is included in status text, command arguments, or the PR evidence.
The native request is bounded, independently validated by the broker and existing
root provisioner, and passes credentials through stdin to the fixed provisioner
only. The returned UUID is verified as a creation receipt.

The existing provisioner now retains exact UTF-8 SSID bytes using the documented
NetworkManager decimal-byte-list keyfile representation and escapes GLib string
values for passphrases. New profiles receive a unique safe internal connection
identifier distinct from their SSID, are inactive with autoconnect disabled, and
use atomic create-only publication and protected permissions. No existing profile
is replaced. A timeout is treated as unacknowledged, with no automatic retry.
The operator refreshes saved networks, selects the new profile and uses the
existing supervised connection workflow. The menu revalidates state and refuses
mutation while the owned updater is running.

The prototype supports ordinary WPA-Personal passphrases and 64-hex keys;
the built-in keypad enters ASCII only. Enterprise, open Wi-Fi, captive portals,
Unicode entry via the keypad, and actual access point compatibility remain outside
this increment. Actual NetworkManager keyfile loading and the touchscreen layout
must be qualified before commissioning. No claim of real hardware success.
Added broker, serialization and menu/entry fixtures; exact-head tests pending.
The existing web provisioner shares the serialization correction, so both
legacy and native provisioning behavior must be included in acceptance.

Remaining: qualify these changes, review broker authority and coordination,
finish guarded installation/rollback and kiosk deployment, test a disposable Pi
with no keyboard, and complete R2B/R2C portable HTTPS and player onboarding.
The draft has not modified any installed Pi, live credentials or network.

## Sixth increment — guarded offline component installation

The credential-entry CI failure was a malformed test source file, repaired in
commit 00997cea4cadffa1d6d9e4384f1fbfb2789aa0ef. No runtime security check was
removed to repair the test.

A separate `scripts/installation/recovery_component_upgrade.py` now exports
an exact Git commit bundle with the fixed recovery component inventory and
predecessor/candidate SHA-256 receipts. It reads committed bytes, not working-tree
edits. Its reviewed manifest is an integrity receipt, not a digital signature;
the operator must independently approve the source commit and manifest digest.
The existing updater installer/backup path is unchanged.

The new root-only offline file transaction refuses unrecognized installed files,
unsafe paths/permissions, unexpected existing new targets, active relevant
services, locked maintenance resources and pending transitions. It checks the
0.1.7 release link and guarded application/updater configuration, preserves
the legitimate service-group ownership of application configuration, and
prepares a durable private backup of exact before/after component bytes
before writing. It installs the four replacement network scripts, four
new recovery runtime files and three generated policy/unit files. The native
socket has a selected ordinary desktop UID, mode 0600, and the native broker
has its own restricted service; these are proposed unit files, not live
commissioning evidence. The application service account is not admitted.

The file installer never starts/stops services, reloads systemd, installs
packages, changes saved profiles, edits desktop autostart or executes the
application. New files use atomic no-replace rename; existing root-controlled
components use atomic replacement under maintenance guards. Rollback validates
all receipts and installed content before restoring exact old/new mixtures.
An administrator must keep services quiescent and must not concurrently edit
files or run other network tools. Unexpected changes stop restoration for
local review; a backup is retained. The transaction is not a live atomic
multi-file system upgrade and does not promise recovery from every storage
or power failure.

Ten isolated Linux fixture tests passed locally, including Git-object export
with a dirty worktree, backup/restore, simulated failed write, partial
transaction recovery, changed config/content refusal, invalid manifest,
pre-existing targets, pending transition/maintenance refusal, corrupted
backup and UID-bound unit generation. The two locally tested source/test
Git blob IDs match the published files. Root filesystem tests use only a
temporary root and mocked service status; the container has no actual Pi,
NetworkManager or compositor. CI on the exact new head is required.

**Do not run the offline installer on production yet.** Separate component
commissioning review must verify the Pi's actual predecessor hashes, installed
dependencies, service sandbox compatibility (including actual profile loading),
root-owned staging, exact unit and policy behavior, desktop account startup
handoff and rollback. The helper intentionally leaves the existing desktop
autostart, live units, app release and credentials untouched. No hardware
acceptance has occurred. R2B/R2C remain pending.

## Seventh increment — guarded desktop startup handoff

All six CI workflows passed on the preceding exact installer commit
572bbd1bfa0dc63e5065cd45a44374068250c16a, including the responsive satellite
suite that failed its compact-header assertion on the earlier revision.
The intermittent assertion has not been explained; no satellite requirement
was removed or relaxed.

The recovery bundle now includes `recovery_desktop_handoff.py` as the fifth
new runtime file. A separate ordinary-desktop-user transaction verifies the
reviewed manifest digest, root-owned runtime bytes, the known original 0.1.7
launcher and existing pinned hub configuration. It recognizes exactly one
standalone direct or supervised launcher command in the Labwc startup file,
parses the before/after shell syntax without executing it, and replaces only
that command. It keeps a separate private durable before/after receipt and
restores only recognized file content. The original launcher, configuration,
browser profile and unrelated startup lines are retained. No installer
runs as root against the desktop home. The handoff refuses active LightDM,
an existing kiosk/updater process, busy shared kiosk lock, or unexpected
file ownership/content. Its process check and lock coordinate known kiosk
actors; a concurrent operator must not manually start an old launcher.

The new startup entry acquires that same lock and launches the native panel
as the ordinary desktop user. Missing native runtime or an initialization
failure before the panel claims the lifecycle may fall back once to the
original direct launcher while retaining the lock. After native startup
ownership is claimed, no second updater or browser is launched by the
fallback path. The shell now explicitly checks GTK initialization and
layer-shell support, and handles desktop termination through its event loop.
The fallback is deliberately limited to pre-start failures, not arbitrary
post-start crashes, forced termination, or corruption of the retained launcher
or configuration. Those cases require separate acceptance and recovery
validation. A fallback launch does not confer native recovery authority.

Thirty isolated tests passed locally: 13 handoff/startup selection fixtures
(including real apply/rollback as an ordinary Linux UID against a disposable
home), 10 component transaction tests, and 7 browser lifecycle tests.
The four new/changed source and test blob IDs match the locally tested files.
No real display server, production service, NetworkManager or Pi was used.

### Maintenance and physical acceptance sequence (not execution authority)

Before any maintenance, independently verify exact-head CI, source scope,
current hub release and all installed predecessor hashes; identify the actual
desktop UID, available GTK/layer-shell dependencies, running service states,
saved-network state and absence of pending transitions. Preserve verified
application and OS-component backups. Do not proceed if hardware access or
rollback cannot be assured. Stage a reviewed exact-commit bundle in a
root-controlled directory and an ordinary-user copy of its nonsecret manifest.
Verify the manifest digest on both copies. Review the native broker sandbox,
socket peer credentials and access from the intended desktop UID, including
negative tests from the app account and remote clients. Qualify actual
NetworkManager profile creation and receipt behavior. Obtain separate
approval for maintenance and any dependency installation.

With the desktop and relevant services quiescent, use the offline root file
transaction only, record its receipt, and inspect all installed files and
generated units. A separately approved activation step must reload systemd,
restore the prior application/network services, validate their status, and
start only the reviewed native socket. Keep the original desktop stopped
until the ordinary-user handoff has been inspected, approved and applied.
Record its separate receipt, then start the desktop and qualify the actual
native panel, original-launcher fallback, profile preservation and local
network operations. The app version remains 0.1.7 during this component
acceptance; the draft web opt-in is not required to test native recovery.

If rollback is necessary, quiesce the desktop and recover pending transitions
first. Restore the exact original desktop autostart using its receipt
**before** removing the root-owned handoff/runtime files. Then quiesce
relevant services, stop/disable the new socket as appropriate, restore the
root component receipt, reload systemd and restore the recorded prior
service state. Verify original health, UI, network and data. Never remove
the handoff runtime while autostart still references it. Do not overwrite
unknown installed state or restore an unrelated updater backup. Actual
service sequencing, package compatibility and failure recovery still need
hardware-specific review; this is a staged design, not an approved live
command script.

No production changes, merge, deployment or version bump. R2A remains
draft pending physical acceptance and review. R2B/R2C remain mandatory
before the final portable release.

## Hardware preflight compatibility correction

Owner read-only inspection identified the installed 0.1.7 application and the
exact historical network component set from c624fdbb84b741c08093456ca97074d61a17270b.
The four core script bodies match the BASE versions except for the interpreter
line. The installer now recognizes that exact four-file cohort via fixed
(BASE manifest predecessor, historical installed predecessor) SHA-256 pairs.
Mixed or unknown core versions remain refused. Rollback backs up and restores
the actual installed bytes, not a reconstructed BASE copy.

Include the existing boot fallback script in the reviewed inventory. The
historical fallback lacks the shared controller locks; the BASE implementation
already has those locks and is the candidate. Accept only its exact BASE or
historical hash; do not change its timer cadence or enablement. This is a
necessary compatibility correction, not an expansion to arbitrary network
components. Verify its actual installed hash and the discovery helper before
maintenance. Additional four fixture tests cover historical-set restoration,
mixed core refusal, mismatch to reviewed manifest and independently known
fallback generation. Exact-head qualification is still required.

The desktop has GTK 3 and the Layer Shell library, but lacks the matching
introspection binding. Package simulation showed only that one new package.
The existing Labwc directory and startup file have group-write permissions,
which the handoff deliberately refuses. Obtain separate owner approval before
the narrowly scoped dependency/permission preparation. No production changes
were performed. Hardware acceptance and R2B/R2C remain open.

## Owner preparation and exact installed N7 fallback

Owner WSL verified commit 5635a74f208ed110b9cffe6e8014a6d8b43d7897:
222/222 network tests and 18/18 physical menu/shell tests passed.
The matching GTK Layer Shell introspection package was installed with no
other package upgrades/removals; both GTK namespaces now import. Group-write
was removed from the Labwc startup file and its directory, preserving content
and ownership.

Additional installed SHA-256 evidence identifies the boot fallback at
29c23de05e1dcec1f6a3068817f5294c6c3604b8, not the earlier N6 snapshot.
Its program body is identical to the BASE fallback, including the shared
controller locks. The exact allowed historical fallback predecessor is now
the observed N7 digest; the earlier N6 fallback is no longer admitted.
The three companion scripts (discovery, existing web socket broker and return
handoff) each match c624fdbb84b741c08093456ca97074d61a17270b, with bodies
identical to BASE except interpreter invocation. No companion changes are
necessary for this compatibility correction; their existing behavior remains
in scope for hardware testing.

Next: review exact-head qualification and perform actual Wayland/touch
readiness, export the reviewed exact-commit bundle in WSL, and inspect
root-controlled staged files on the hub. No live component replacement,
network switch, desktop handoff, merge or deployment is authorized by this
preparation. Actual service sandbox and rollback checks remain mandatory.

## Physical acceptance corrective increment: native broker lifecycle

The owner reports a confirmed native console outage after repeated ordinary
network menu operations: systemd's default five starts per ten seconds
caused service start-limit-hit and socket service-start-limit-hit. Replace
the one-request process lifetime with a persistent sequential accept loop,
retaining per-request peer credentials, current root-owned policy, framing,
timeouts, fixed operation allowlist and independent recovery timers.
Remove the obsolete 150-second total runtime limit. Retain systemd's normal
failure/start-rate protection, service sandbox and socket permissions.
Sanitize logged request failure categories; do not log credentials.
Add focused fixtures for 24 requests on one listener and continued service
after policy revocation, wrong UID, invalid input and client disconnect.

The owner recovered the home Wi-Fi through a phone, reporting no automatic
return within three to five minutes. Current journals are completed and
confirmed, with no pending transition. These final states do not establish
whether the original rollback failed; the legacy web return handoff can
complete a pending hotspot transition before beginning its own return.
Collect event timestamps and relevant worker logs before attributing the
second issue. Pause further switching, credential and reboot acceptance.

The installed candidate remains d1235cab341566448eaf5a69a226fb898ff304c9.
Exact-head CI and an actual repeated-request test are mandatory for the
correction. Existing installed root component and desktop receipts must
be preserved. A separately reviewed, exact predecessor/candidate
two-file broker/service update and rollback is required; do not run the
original create-only installer again on the already upgraded Pi. No live
application, network profile, HTTPS or satellite change is performed here.

## Physical acceptance corrective increment: touchscreen fallback

The corrected native broker passed 60 consecutive live requests with one
unchanged process and zero restarts. During subsequent repeated network
switching, the owner reported a frozen touchscreen and unsuccessful
association to the visible private hotspot from two clients. Wired
maintenance access showed the Pi/application/broker still healthy, low load,
no recorded throttling, a confirmed hotspot, settled journals, and an active
Labwc process. The kernel recorded two unintentional Waveshare USB HID
disconnect/re-enumerations near the switch. A nonexclusive evdev test received
real input after re-enumeration, but touch did not operate the interface.
Restarting LightDM alone restored the desktop. This supports a targeted
desktop fallback, not proof of a generic compositor freeze detector, a
defective cable, or a common cause with the Wi-Fi association issue.

Draft a separate hub-only root watchdog and inactive service/timer. Poll
the exact commissioned USB port/vendor/product, a unique udev-classified
touchscreen evdev generation, and the commissioned Labwc process epoch.
Establish a stable baseline; detect a changed generation under the same
desktop only after 20 seconds of stable observations. Missing, ambiguous,
flapping or unclassified devices are not grounds for restart. A replacement
desktop establishes a new baseline. The deliberate tradeoff is one desktop
restart after a stable unexpected re-enumeration, even if touch may already
have recovered. This does not detect unrelated frozen GUI states.

Commissioning requires a separately reviewed root-owned 0600 policy
at /etc/initiativetracker/touch-recovery.json, initially enabled=false,
with keys usb_port, vendor, product, uid, enabled. The physical console
policy must agree with the ordinary UID. Use observation-only mode to
verify the actual USB classification, topology, unique compositor process
and repeated sampling on the Pi; do not enable the action on this evidence
alone. No policy, units, service enablement, installer integration or live
activation are included on the installed Pi by this draft increment.

If separately armed, an independent fixed LightDM-only restart may be
scheduled after revalidating the exact stable device, same desktop and
policy, and acquiring existing updater/controller locks non-blockingly
with terminal journals and no active known updater. Persist a consumed
incident and attempt count before scheduling the asynchronous systemd job;
release shared locks immediately to avoid deadlock with UI shutdown.
No retry of the same generation, at least five minutes between attempts,
maximum two restart requests per boot. These gates coordinate existing
known actors; they cannot prevent a concurrent administrator from starting
an unrelated job. The app, broker, timers, network profiles, certificates
and data are not restarted or modified. No web or remote restart endpoint
or privilege escalation for the kiosk account.

Pure policy fixtures cover stable/unstable samples, observation-only mode,
one attempt per incident, cooldown/cap, compositor replacement, changed
policy, invalid state, and guard/recheck before the one fixed restart
command. Exact-head CI and actual device observation, controlled restart,
update/transition deferral, runtime unit sandbox and rollback qualification
remain required. The Wi-Fi association failure is a separate blocker;
restarting the desktop is not assumed to correct it. Keep PR draft.

## Normal network page integration — transport foundation

The physical 0.1.7 baseline now has owner-observed passes for core native
network switching, bidirectional rollback and cancellation, credential
staging, disconnected recovery, offline phone HTTPS, normal boot, and
application-independent recovery. A synthetic-generation watchdog test
qualified the real guarded LightDM restart. Preserve those installed bytes
and receipts until replacement candidates are separately qualified.

The existing application-account web socket broker also exits after every
request. It has the same lifecycle pattern that previously exhausted the
physical broker's systemd service start limit. This is a source-review
finding, not a new observed failure of the web socket on the hub.
Make its listener resident with one bounded request per connection, an
absolute request read deadline, duplicate-field rejection, and isolated
refused/disconnected clients. Preserve current socket ownership/mode,
application UID validation, fixed command allowlist, controller timeouts,
credential response behavior and service sandbox. No new root action,
remote access, native socket permissions or service rate-limit relaxation
is introduced in this increment. Test 60 consecutive requests through one
listener and recovery from bad input and disconnected clients. Existing
legacy web actions remain unchanged; this transport fix does not claim
exact-transition parity.

Next integration stages:

1. Define a bounded exact-state protocol for the normal physical Network
   Status page. Reuse the tested controller identities and eligibility
   rules for status, confirmation, cancellation, staging and disconnected
   recovery. A read-only status must not scan or mutate networks. Distinguish
   active AP from client reachability, show broadcast SSID and useful
   confirmation deadline. No implicit confirmation or stale operation
   replay. Any additional delegation to the existing application account
   must be explicit, root-gated and separately reviewed; the normal web
   account must not gain access to the independent native socket.
2. Integrate a touch-friendly page at /setup/network-status, retaining the
   existing Hub Setup link and clear Back to Hub Setup navigation. Provide
   saved-network selection, masked credential entry, hotspot QR, password
   controls and pending-operation status. Preserve trusted HTTPS, actual
   local connection provenance, exact Origin, antiforgery and no-store
   behavior. Remote DM/player/display must not acquire physical authority.
3. Remove persistent floating controls only after page parity is qualified.
   Preserve an independent native emergency screen on application/TLS
   failure and a deliberate physically accessible route when the browser
   itself is unusable. A health endpoint alone cannot establish GUI
   responsiveness. Qualify that route on the real touchscreen rather than
   assume an untested gesture or hidden control works. Keep the watchdog
   independent and leave the current fallback unchanged until then.
4. Qualify exact-head source, browser/authorization regressions, real
   Pi service lifecycles, controlled startup without available saved
   Wi-Fi, and player/DM/display connectivity. Review integration scope,
   rollback receipts and release candidate before any live app upgrade.

This increment is draft source only. The physical console, desktop
handoff, watchdog, web page and installed Pi configuration are unchanged.

### Exact-state web command protocol (draft, not commissioned)

The transport-only resident web broker revision passed all six exact-head
CI workflows. Add a separate versioned physical-v1 command family on the
existing application-account web socket. This deliberately does not change
the installed independent native socket, UID, watchdog or controller bytes.
The root gate /etc/initiativetracker/network/physical-web-v1.enabled must be
a protected root:root 0600 regular file with exactly
ENABLE_PHYSICAL_WEB_V1=yes followed by a newline; absent means the existing
legacy web protocol remains unchanged, malformed means mutations fail closed.
Only commission after the complete physical page and migration plan pass.

Snapshot is read-only (actual native status and saved profiles; no scan).
The seven exact-state switch/recovery operations are restricted to their
existing native dispatch functions: begin-hotspot, recover-hotspot,
begin-return, confirm-hotspot, cancel-hotspot, confirm-return, cancel-return.
Each operation requiring an identity must carry its exact canonical UUID.
No new arbitrary commands, credential mutations, desktop restarts or native
socket access. Reuse the exact SHA-256-pinned, root-owned, hardware-qualified
physical_console_recovery.py source and its commissioned policy; verify on
each request, do not run its socket server or import from a writable path.
A version change requires deliberate review of the pin. Bound response size.

The trust boundary is important: the existing web application's OS service
UID is the delegated principal when the root gate is armed. The HTTP page
must independently enforce physical HTTPS provenance, exact Origin and
antiforgery; the broker cannot prove a particular request originated from a
physical browser. An attacker controlling that service UID could invoke the
delegated operations. No assertion of OS-level physical-only authority for
the web broker is made. The independent native broker remains separate.
While the gate is present and valid, legacy web mutations (including the
implicit-confirmation handoff and old credential/password requests) are
refused; status and the existing local-setup QR read remain available.
This prevents old web confirmation from targeting a different transition.
Do not arm with legacy workers or a transition in progress. The future
physical page must supply replacements for credential/password workflows and
appropriate remote DM read-only messaging before arming. Do not install or
arm this protocol independently on the live hub yet.

Add ten protocol fixtures for exact IDs and allowlist, disabled/malformed gate,
legacy compatibility/conflict refusal, peer identity, bounded response,
native policy and version pin, read-only snapshot and exact dispatch/refusal.
Actual service sandbox, native/web coexistence and complete web-page tests
remain required. No installed changes, release or merge.

### Draft physical page switching parity

Wire /setup/network-status to the separate gated exact-state protocol.
Use a bounded newline-framed socket response and validated typed snapshot;
show pending identities only on the authorized physical HTTPS page and
send them back with confirm/cancel. Re-read state on every mutation and
let the root controller revalidate target and identity under its locks.
Legacy HTTP remains read-only; unavailable exact-state never falls back to
legacy mutations. Preserve actual local transport checks, exact Origin,
antiforgery and no-store policy. Use POST/Redirect/GET with only a fixed
nonsecret result code; refreshing the page does not replay a command.
The active profile and IP are not treated as evidence of remote reachability.

The draft page covers hotspot begin, disconnected hotspot recovery,
saved-network selection, exact confirmation and cancellation, and UTC
deadlines; use existing Setup QR for now. Credential staging, hotspot
password management, touch keyboard, remote-DM read-only messaging and
the final native emergency presentation are separate remaining work.
Do not arm the root gate or replace installed controls yet.

Update physical HTTPS fixture tests for exact identity, stale/missing
identity rejection, cancellation, unavailable state/no fallback, explicit
disconnected recovery, POST redirect and read-only/remote authorization.
Add typed snapshot parsing and eligibility fixtures. The .NET and Razor
changes require exact-head CI and actual kiosk browser qualification.

### Credential entry and local QR — draft increment

CI on 00994d95 exposed CS0234: the neighboring Pages.SecureAccess
namespace shadowed the SecureAccess header-helper type. The focused
a56ff6c8 revision qualifies the reference globally; no header policy is
relaxed. The previous failure remains part of the qualification record.

Extend the separately root-gated protocol with exactly one credential
operation, physical-v1-stage-wifi, using the pinned native validation,
stable-hotspot eligibility and inactive unique-profile provisioner.
No activation, password rotation, generic dispatch or legacy fallback.
The existing web service sandbox cannot write NetworkManager profiles.
Include an inactive example drop-in for the narrow required writable
directory, NOT loaded or enabled by this source. Commission it only
alongside a verified broker, root gate and migration/rollback procedure.
Do not expand the installed legacy service's sandbox today.

On the physical HTTPS page, use the existing local Wi-Fi QR mechanism
and a masked credential form with a standalone touchscreen keyboard.
The form requires a settled hotspot and uses POST/Redirect/GET, exact
Origin, transport provenance and antiforgery. Passwords are not rendered,
logged, put in URLs or persisted in app state; no automatic retry or
activation. The temporary serialized byte buffer is cleared best effort;
managed strings cannot promise secure memory erasure. The keyboard
supports printable ASCII, selection edits, backspace, clear and password
masking without network calls or browser storage. Extend root protocol,
web authorization/credential and Node keyboard tests.

Remaining: separately qualified inactive-hotspot password rotation,
normal remote DM messaging, emergency presentation/no persistent floating
controls, integrated browser and real Pi service/sandbox qualification,
safe migration and offline/player/display acceptance. No live changes.

The namespace-corrected revision a56ff6c8 passed the Windows build/tests,
while both browser qualification workflows identified a read-only heading
regression (the existing physical status page test waited for the exact
`Hub network status` heading). Preserve that established read-only heading
when no exact-state command snapshot is available. The existing browser
assertions, including the absence of mutation forms in read-only mode,
are unchanged. Exact-head qualification of the credential increment and
this correction is still required.

### QR regression qualification correction

Exact-head cdc75889 passed four of six workflows, including private HTTPS
443, Windows portable, fresh installer and branding documentation.
Linux integrated application tests in the remaining two workflows reported
298 passed, three skipped and one failed, at the newly added QR assertion
in CredentialEntryAndQrRemainPhysicalAndDoNotEchoOrSwitch. The assertion
expected a literal unescaped MIME type in Razor HTML. Inspect the actual
QR image src attribute after HTML decoding, verify the exact data URI
prefix, decode its Base64 bytes and parse the SVG root and nonempty image
content; retain no-plaintext-password assertions. Also decode legacy
read-only HTML for the negative image/alt checks. This is a test-only
correction for the likely HTML encoding mismatch, not proof that the
previous response rendered the correct QR. Exact-head CI must establish
that the stronger attribute/content and subsequent credential checks
actually pass. No changes to the installed hub or satellite.

Owner intends to use the existing commissioned 0.1.7 hub and unchanged
satellite for today's game. Core native offline recovery has been
physically qualified; full portable onboarding and satellite
reconnection on this exact baseline have not. Keep current installed
components and existing profile/origin. Check actual same-network
satellite display and live update before relying on it; no automatic
Wi-Fi following claim, fresh installer, pre-game deployment, or merge.

## Game-session blocker — secure browser invitation cutover

Owner reports the December 12 game joined via QR (apparently the
initiative-*.local:5000 URL), loaded player characters, logged in as DM
and added NPCs. DM adding an existing player character, player joining
initiative and opening the character portrait interface prompted browser
file downloads and did not work. The game could not use the tracker.
No HTTP trace or downloaded file contents were supplied; the installed
0.1.7 source establishes a consistent failure mechanism, not a recorded
on-device response. TrackerUrlService prioritizes legacy PublicBaseUrl
and friendly HTTP discovery even when trusted browser TLS is enabled.
SecureAccess explicitly requires trusted HTTPS for AddPlayerCharacter,
JoinEncounter, UpdateEncounterInitiative, SetHpPrivacy and /appearance.
Both browser guards could return a bare HTTP 426 with no navigable
explanation. Keep those authority gates; do not weaken ownership,
antiforgery, HP privacy, certificate or approval requirements.

Prioritize this blocker over remaining interface polish. Base: the QR
qualification revision 148e6cf1 passed all six workflows. Preserve its
network page, native controller and desktop/watchdog work.
Use a dedicated browser invitation base from the configured trusted
origin when TLS is enabled, including setup player/DM/display/network
QRs and DM invitation links, regardless of legacy LAN configuration or
untrusted Host/forwarded headers. Preserve ordinary LAN discovery and
existing satellite URL/profile; no automatic Wi-Fi following or remote
DNS publication. TLS disabled retains legacy development behavior; TLS
enabled but unavailable never advertises an insecure substitute.
Prevent caching invitation QR responses. Give protected HTTP refusals
an explicit non-cacheable HTML page and fixed secure entry links, without
redirecting or replaying the original mutation, echoing request data,
relaxing status or moving credentials between origins. Media failures
stay non-image refusals. Add a nonfloating warning on legacy gameplay
pages (not the satellite display).

Add fixture tests for legacy override precedence, canonical 443/5445
URLs, actual setup/DM QR SVG and PNG payloads, read-only physical access,
legacy HTTP refusal with no mutation, approved HTTPS DM add and player
join/update/HP privacy/portrait navigation. Retain all existing security
regressions. Exact-head CI and actual iOS/mobile offline hotspot game
journey are release gates. Test using new QR or manual canonical HTTPS
entry with existing player profiles, not just the health endpoint:
DM/player secure login and approval, both ways of adding characters,
initiative/turn changes, HP privacy, portrait access/upload, NPCs and
satellite live updates, no downloads. Qualify actual DNS/443 reachability
on offline AP and changed external networks separately (R2B). No live
update, merge or broad infrastructure changes in this increment.
