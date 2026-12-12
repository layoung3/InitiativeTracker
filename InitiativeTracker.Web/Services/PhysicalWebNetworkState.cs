using System.Globalization;
using System.Text;
using System.Text.Json;

namespace InitiativeTracker.Web.Services;

/// <summary>Bounded broker snapshot; not proof of remote client reachability.</summary>
public sealed record PhysicalWebNetworkState(
    string Active, string HotspotState, string ReturnState,
    bool HotspotEnabled, bool ReturnEnabled,
    string? HotspotTransitionId, string? ReturnTransitionId,
    DateTimeOffset? HotspotDeadlineUtc, DateTimeOffset? ReturnDeadlineUtc,
    IReadOnlyList<NetworkStatusService.SavedNetwork> SavedNetworks)
{
    public const string Hotspot = "InitiativeTracker-Recovery";
    public bool IsHotspot => Active == Hotspot;
    public bool IsDisconnected => Active is "" or "--" or "unknown";
    public bool IsExternal => !IsDisconnected && !IsHotspot && Active != "Unavailable";
    public bool HotspotSettled => HotspotState is "none" or "recovered" or "completed";
    public bool ReturnSettled => ReturnState is "none" or "confirmed" or "rolled_back";
    public bool Settled => HotspotSettled && ReturnSettled;
    public bool CanStageWifi => Settled && IsHotspot && ReturnEnabled;

    internal static bool ValidCredentials(string? ssid, string? password) =>
        ssid is not null && Encoding.UTF8.GetByteCount(ssid) is >= 1 and <= 32 &&
        !ssid.Any(char.IsControl) &&
        password is not null &&
        ((password.Length is >= 8 and <= 63 && password.All(c => c >= 32 && c <= 126)) ||
         (password.Length == 64 && password.All(Uri.IsHexDigit)));

    internal static bool CanonicalId(string? value) =>
        Guid.TryParseExact(value, "D", out var id) && id.ToString("D") == value;

    internal static bool ValidRequest(string action, string? identity) => action switch
    {
        "snapshot" or "begin-hotspot" or "recover-hotspot" => identity is null,
        "begin-return" or "confirm-hotspot" or "cancel-hotspot" or "confirm-return" or "cancel-return"
            => CanonicalId(identity),
        _ => false
    };

    // UI eligibility is a convenience and a server-side early rejection, not
    // a replacement for exact identity and target checks under controller locks.
    public bool Allows(string action, string? identity = null) =>
        ValidRequest(action, identity) && (action switch
        {
            "begin-hotspot" => Settled && HotspotEnabled && IsExternal,
            "recover-hotspot" => Settled && HotspotEnabled && IsDisconnected,
            "begin-return" => Settled && ReturnEnabled && IsHotspot &&
                SavedNetworks.Any(n => n.Uuid == identity),
            "confirm-hotspot" => HotspotEnabled && HotspotState == "pending" && ReturnSettled &&
                HotspotTransitionId == identity && HotspotDeadlineUtc.HasValue && IsHotspot,
            "cancel-hotspot" => HotspotEnabled && HotspotState == "pending" && ReturnSettled &&
                HotspotTransitionId == identity,
            "confirm-return" => ReturnEnabled && ReturnState == "pending" && HotspotSettled &&
                ReturnTransitionId == identity && ReturnDeadlineUtc.HasValue && IsExternal,
            "cancel-return" => ReturnEnabled && ReturnState == "pending" && HotspotSettled &&
                ReturnTransitionId == identity,
            _ => false
        });

    internal static PhysicalWebNetworkState? Parse(JsonElement reply)
    {
        try
        {
            if (reply.GetProperty("ok").ValueKind != JsonValueKind.True) return null;
            var state = reply.GetProperty("state");
            var active = Text(state, "active", 256);
            var hotspot = Text(state, "hotspotState", 32);
            var returning = Text(state, "returnState", 32);
            if (hotspot is not ("none" or "recovered" or "completed" or "pending" or
                "target_validated" or "restore_previous" or "activate_recovery") ||
                returning is not ("none" or "confirmed" or "rolled_back" or "pending" or "failed"))
                return null;

            var hotspotEnabled = state.GetProperty("hotspotEnabled").GetBoolean();
            var returnEnabled = state.GetProperty("returnEnabled").GetBoolean();
            var hotspotId = TransitionId(state, "hotspotTransitionId", hotspot);
            var returnId = TransitionId(state, "returnTransitionId", returning);
            var hotspotDeadline = Text(state, "hotspotDeadlineUtc", 64);
            var returnDeadline = Text(state, "returnDeadlineEpoch", 64);
            DateTimeOffset? h = null, r = null;
            if (hotspotDeadline.Length != 0)
            {
                if (hotspot != "pending" || !DateTimeOffset.TryParseExact(hotspotDeadline,
                    "yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture,
                    DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var deadline))
                    return null;
                h = deadline;
            }
            if (returnDeadline.Length != 0)
            {
                if (returning != "pending" || !double.TryParse(returnDeadline, NumberStyles.Float,
                    CultureInfo.InvariantCulture, out var epoch) || !double.IsFinite(epoch) ||
                    epoch < 0 || epoch > 253402300799d)
                    return null;
                r = DateTimeOffset.FromUnixTimeMilliseconds((long)(epoch * 1000));
            }
            var profiles = reply.GetProperty("profiles");
            if (profiles.ValueKind != JsonValueKind.Array || profiles.GetArrayLength() > 64) return null;
            var saved = new List<NetworkStatusService.SavedNetwork>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var profile in profiles.EnumerateArray())
            {
                var name = Text(profile, "name", 256);
                var uuid = Text(profile, "uuid", 36);
                if (name.Length == 0 || !CanonicalId(uuid) || !seen.Add(uuid)) return null;
                saved.Add(new(name, uuid));
            }
            return new(active, hotspot, returning, hotspotEnabled, returnEnabled,
                hotspotId, returnId, h, r, saved.AsReadOnly());
        }
        catch (Exception ex) when (ex is KeyNotFoundException or InvalidOperationException
            or FormatException or ArgumentException or OverflowException)
        {
            return null;
        }
    }

    private static string Text(JsonElement obj, string key, int max)
    {
        var value = obj.GetProperty(key).GetString();
        if (value is null || value.Length > max || value.Any(char.IsControl))
            throw new FormatException("Invalid network state.");
        return value;
    }

    private static string? TransitionId(JsonElement obj, string key, string state)
    {
        var value = obj.GetProperty(key);
        if (value.ValueKind == JsonValueKind.Null) return null; // legacy pending, not controllable
        var id = value.GetString();
        if (state != "pending" || !CanonicalId(id)) throw new FormatException("Invalid transition identity.");
        return id;
    }
}
