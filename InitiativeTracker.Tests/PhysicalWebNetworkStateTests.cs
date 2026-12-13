using System.Text.Json;
using InitiativeTracker.Web.Services;

namespace InitiativeTracker.Tests;

public sealed class PhysicalWebNetworkStateTests
{
    private const string Id = "a2345678-1234-1234-1234-123456789abc";
    private const string Fixture = """
        {"ok":true,"state":{"active":"InitiativeTracker-Recovery","hotspotState":"pending","returnState":"confirmed",
        "hotspotEnabled":true,"returnEnabled":true,"hotspotTransitionId":"a2345678-1234-1234-1234-123456789abc",
        "returnTransitionId":null,"hotspotDeadlineUtc":"2026-12-12T21:03:00Z","returnDeadlineEpoch":""},
        "profiles":[{"name":"Home","uuid":"12345678-1234-1234-1234-123456789abc"}]}
        """;

    private static PhysicalWebNetworkState? Parse(string json)
    {
        using var document = JsonDocument.Parse(json);
        return PhysicalWebNetworkState.Parse(document.RootElement);
    }

    [Fact]
    public void PendingSnapshotRequiresExactIdentity()
    {
        var state = Assert.IsType<PhysicalWebNetworkState>(Parse(Fixture));
        Assert.True(state.Allows("confirm-hotspot", Id));
        Assert.True(state.Allows("cancel-hotspot", Id));
        Assert.False(state.Allows("confirm-hotspot"));
        Assert.False(state.Allows("confirm-hotspot", Id.ToUpperInvariant()));
        Assert.False(state.Allows("begin-return", state.SavedNetworks[0].Uuid));
        Assert.Equal(TimeSpan.Zero, state.HotspotDeadlineUtc!.Value.Offset);
    }

    [Fact]
    public void MalformedOrAmbiguousSnapshotIsRefused()
    {
        foreach (var invalid in new[]
        {
            "{}",
            Fixture.Replace("\"ok\":true", "\"ok\":false"),
            Fixture.Replace("\"hotspotEnabled\":true", "\"hotspotEnabled\":\"true\""),
            Fixture.Replace(Id, "wrong"),
            Fixture.Replace("\"pending\"", "\"unknown-state\""),
            Fixture.Replace("2026-12-12T21:03:00Z", "bad-deadline"),
            Fixture.Replace("\"returnDeadlineEpoch\":\"\"", "\"returnDeadlineEpoch\":\"123\""),
            Fixture.Replace("\"name\":\"Home\"", "\"name\":\"\""),
            Fixture.Replace("\"profiles\":[", "\"profiles\":[{\"name\":\"Duplicate\",\"uuid\":\"12345678-1234-1234-1234-123456789abc\"},")
        })
            Assert.Null(Parse(invalid));
    }

    [Fact]
    public void LegacyOrConflictingPendingStateOffersNoUnsafeOperation()
    {
        var legacy = Assert.IsType<PhysicalWebNetworkState>(Parse(Fixture.Replace("\"" + Id + "\"", "null")));
        Assert.False(legacy.Allows("confirm-hotspot", Id));
        Assert.False(legacy.Allows("cancel-hotspot", Id));
        var state = Assert.IsType<PhysicalWebNetworkState>(Parse(Fixture));
        var conflict = state with { ReturnState = "pending", ReturnTransitionId = Id };
        Assert.False(conflict.Allows("confirm-hotspot", Id));
        Assert.False(conflict.Allows("cancel-hotspot", Id));
        Assert.False(conflict.Allows("cancel-return", Id));
    }
}
