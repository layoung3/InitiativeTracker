# CP15-R2B — portable trusted HTTPS (incremental design)

Baseline: 71cd125713cbe151c6a7623f19908695e8c6f010, all six existing
CI workflows successful. Preserve the installed 0.1.7 application and
commissioned native recovery components. No release, merge or live change.

## Gameplay blocker review

The invitation cutover separates canonical browser URLs from legacy LAN
discovery, does not replay refused POSTs or weaken secure grants, and has
actual guarded route and rendered QR fixture coverage. The reported game
failure is consistent with the installed HTTP 426 behavior but no actual
game response trace was retained. The new fix requires real mobile browser
and satellite end-to-end acceptance, not simply a passing health check.

## First R2B source increment: pure ingress binding planner

The existing private443 renderer requires fixed exact interface/address
bindings. Changing a DHCP lease or moving to another network can leave those
bindings stale. Add a pure planner that takes an explicitly approved
interface/profile inventory, one active-profile snapshot and one assigned-
address snapshot. Only exact current RFC1918 addresses on approved
interface/profile pairs are selected; ULA requires explicit per-pair opt-in.
Unapproved, public, link-local and shared-CGNAT addresses are excluded.
Reject ambiguous address ownership, malformed input and oversized plans.
An empty plan means no eligible remote ingress, not reuse the previous plan.

This function is deliberately not called by production or any unit.
Its inputs are assumed to be trusted, current, coherent snapshots; they are
not proof of profile activation, address provenance, or client reachability.
The existing fixed recovery AP and loopback rules remain untouched.
Six isolated Python tests passed on locally authored source and tests.
Exact-head CI and integration with the existing renderer remain required.

## Next increments and decision gates

1. Implement a bounded read-only snapshot collector with exact active
   NetworkManager UUID/interface mapping, address lifecycle validation,
   approved Ethernet/Wi-Fi interface scope, ambiguity checks and repeat
   observation. Preserve the fixed commissioned AP identity/address; do
   not admit arbitrary APs, stale leases, virtual devices or unapproved
   profiles. Establish how physical Wi-Fi selection authorizes a new
   profile; do not silently trust all saved profiles.
2. Extend the existing renderer for explicit loopback-only mode when
   disconnected. Compare planner output against exact current addresses.
   Preserve source IP, fib-local guard, original-destination proof,
   direct-backend denial and loopback authorization. No broad listener,
   public exposure, SNAT or unrelated nftables changes.
3. Design a single serialized, root-owned atomic replacement of only the
   dedicated ingress table; validate immediately before application, handle
   concurrent profile/lease change, stale conntrack, failures, startup,
   missed events and controller coordination. No live dispatcher or
   systemd unit commissioning until real isolated network namespace tests
   and rollback review pass.
4. Qualify the existing managed hotspot DNS and actual offline client TLS
   journey with default iOS/Android settings, exact A/AAAA/HTTPS responses
   and no loopback leakage. External Wi-Fi is supported only when client
   resolution and peer connectivity work. Offer the local touchscreen AP
   fallback; do not promise arbitrary venue Wi-Fi support. No public DNS
   publication of private addresses, relay, router edits, or manual phone
   DNS as the accepted path.
5. Complete actual DM/player/display gameplay and physical interface
   acceptance. Preserve the satellite's existing discovery/profile behavior
   until its independent network coordination checkpoint.

Cloudflare DNS/ACME remains the current public-trust certificate lifecycle.
Media remains hub-local and protected; do not introduce CDN dependency
into gameplay. Hosted update distribution and any permitted external
character integration are separate future work. No cloud changes here.
