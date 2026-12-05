using System.Net;
using InitiativeTracker.Web.Services;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;

namespace InitiativeTracker.Tests;

public sealed class PhysicalHubNetworkRecoveryTests
{
    private const string Route = "/setup/network-status";
    private const string SavedUuid = "12345678-1234-1234-1234-123456789abc";

    private sealed class Recovery : IPhysicalHubNetworkRecovery
    {
        public bool Enabled { get; set; } = true;
        public bool Hotspot { get; set; }
        public int Reads { get; private set; }
        public bool Accept { get; set; } = true;
        public List<(string Action, string? Uuid)> Calls { get; } = [];

        public Task<NetworkStatusService.Snapshot> ReadAsync(CancellationToken cancellationToken)
        {
            Reads++;
            return Task.FromResult(new NetworkStatusService.Snapshot(
                "wlan0", Hotspot ? "InitiativeTracker-Recovery" : "Fixture Wi-Fi",
                Hotspot ? "10.84.0.1" : "192.168.4.1", true, true, [], null,
                [new("Fixture Wi-Fi", SavedUuid)], true));
        }

        public Task<(bool Success, string Message)> RunAsync(string action, string? uuid,
            CancellationToken cancellationToken)
        {
            Calls.Add((action, uuid));
            return Task.FromResult((Accept, "fixture result"));
        }
    }

    private static SecureAccessWebTests.Host Create(Recovery recovery) =>
        new(configure: services =>
        {
            services.RemoveAll<IPhysicalHubNetworkRecovery>();
            services.AddSingleton<IPhysicalHubNetworkRecovery>(recovery);
        });

    private static FormUrlEncodedContent Form(string token, string? uuid = null)
    {
        var values = new Dictionary<string, string> { ["__RequestVerificationToken"] = token };
        if (uuid is not null) values["savedUuid"] = uuid;
        return new(values);
    }

    [LinuxFact("Physical network handler integration uses the Linux HTTPS fixture.")]
    public async Task LocalHttpsCanOperateBothDirectionsWithoutRemoteDmDependency()
    {
        var recovery = new Recovery();
        using var host = Create(recovery);
        using var screen = host.Client(physical: true);
        var html = await (await screen.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Switch to private hotspot", html);
        Assert.Contains("Back to Hub Setup", html);
        var token = await screen.Token(Route);
        Assert.Equal(HttpStatusCode.OK,
            (await screen.Send(Route + "?handler=BeginHotspot", Form(token))).StatusCode);
        Assert.Equal(("begin-hotspot", (string?)null), Assert.Single(recovery.Calls));

        recovery.Hotspot = true;
        html = await (await screen.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Connect to saved Wi-Fi", html);
        Assert.Contains(SavedUuid, html);
        token = await screen.Token(Route);
        Assert.Equal(HttpStatusCode.OK,
            (await screen.Send(Route + "?handler=ConfirmHotspot", Form(token))).StatusCode);
        Assert.Equal(HttpStatusCode.OK,
            (await screen.Send(Route + "?handler=BeginReturn", Form(token, SavedUuid))).StatusCode);
        recovery.Hotspot = false;
        Assert.Equal(HttpStatusCode.OK,
            (await screen.Send(Route + "?handler=ConfirmReturn", Form(token))).StatusCode);
        Assert.Equal(new (string, string?)[]
        {
            ("begin-hotspot", null), ("confirm-hotspot", null),
            ("begin-return", SavedUuid), ("confirm-return", null)
        }, recovery.Calls);
        host.DeleteOnDispose();
    }

    [LinuxFact("Physical network handler integration uses the Linux HTTPS fixture.")]
    public async Task RemoteClientsLegacyHttpBadOriginAndMissingCsrfNeverInvokeBridge()
    {
        var recovery = new Recovery();
        using var host = Create(recovery);
        using var physical = host.Client(physical: true);
        using var remote = host.Client();
        using var legacy = host.Client(physical: true, http: true);

        var legacyHtml = await (await legacy.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Read-only information on the physical hub", legacyHtml);
        Assert.DoesNotContain("Switch to private hotspot", legacyHtml);
        Assert.DoesNotContain(SavedUuid, legacyHtml);
        var token = await physical.Token(Route);
        remote.Client.DefaultRequestHeaders.Add("X-Forwarded-For", "127.0.0.1");
        remote.Client.DefaultRequestHeaders.Add("X-Forwarded-Proto", "https");
        Assert.Equal(HttpStatusCode.NotFound, (await remote.Send(Route)).StatusCode);
        // Reuse the exact valid fixture token/cookies to prove that remote
        // transport provenance is checked independently of antiforgery.
        foreach (var cookie in physical.Cookies)
            remote.Cookies[cookie.Key] = cookie.Value;
        Assert.Equal(HttpStatusCode.NotFound,
            (await remote.Send(Route + "?handler=BeginHotspot", Form(token))).StatusCode);
        foreach (var cookie in physical.Cookies)
            legacy.Cookies[cookie.Key] = cookie.Value;
        Assert.Equal(HttpStatusCode.Forbidden,
            (await legacy.Send(Route + "?handler=BeginHotspot", Form(token))).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden,
            (await physical.Send(Route + "?handler=BeginHotspot", Form(token), origin: false)).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest,
            (await physical.Send(Route + "?handler=BeginHotspot", new FormUrlEncodedContent([]))).StatusCode);
        Assert.Empty(recovery.Calls);
        host.DeleteOnDispose();
    }

    [LinuxFact("Physical network handler integration uses the Linux HTTPS fixture.")]
    public async Task DisabledOrIneligibleOperationsFailClosedAndRefusalsRemainVisible()
    {
        var recovery = new Recovery { Hotspot = true };
        using var host = Create(recovery);
        using var physical = host.Client(physical: true);
        var token = await physical.Token(Route);
        foreach (var uuid in new[] { "not-a-uuid", Guid.NewGuid().ToString("D") })
        {
            var reply = await physical.Send(Route + "?handler=BeginReturn", Form(token, uuid));
            Assert.Equal(HttpStatusCode.OK, reply.StatusCode);
            Assert.Contains("not available for the current connection", await reply.Content.ReadAsStringAsync());
        }
        await physical.Send(Route + "?handler=BeginHotspot", Form(token));
        Assert.Empty(recovery.Calls);
        recovery.Enabled = false;
        Assert.Equal(HttpStatusCode.Forbidden,
            (await physical.Send(Route + "?handler=BeginReturn", Form(token, SavedUuid))).StatusCode);
        Assert.Empty(recovery.Calls);
        recovery.Enabled = true;
        recovery.Accept = false;
        var refused = await physical.Send(Route + "?handler=BeginReturn", Form(token, SavedUuid));
        Assert.Equal(HttpStatusCode.OK, refused.StatusCode);
        Assert.Contains("controller refused", await refused.Content.ReadAsStringAsync());
        Assert.Single(recovery.Calls);
        host.DeleteOnDispose();
    }

    [LinuxFact("Physical network navigation integration uses the Linux HTTPS fixture.")]
    public async Task LocalDmGetsHomeShortcutOnlyWhenPhysicalRecoveryIsEnabled()
    {
        var recovery = new Recovery { Enabled = false };
        using var host = Create(recovery);
        using var screen = host.Client(physical: true);
        await screen.Bootstrap();
        var html = await (await screen.Send("/dm")).Content.ReadAsStringAsync();
        Assert.DoesNotContain("title=\"Return to hub setup\"", html);
        recovery.Enabled = true;
        html = await (await screen.Send("/dm")).Content.ReadAsStringAsync();
        Assert.Contains("title=\"Return to hub setup\"", html);

        using var remote = host.Client();
        await remote.Bootstrap();
        html = await (await remote.Send("/dm")).Content.ReadAsStringAsync();
        Assert.DoesNotContain("title=\"Return to hub setup\"", html);
        Assert.Empty(recovery.Calls);
        host.DeleteOnDispose();
    }
}
