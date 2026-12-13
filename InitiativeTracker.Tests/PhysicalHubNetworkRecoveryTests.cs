using System.Net;
using InitiativeTracker.Web.Services;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;

namespace InitiativeTracker.Tests;

public sealed class PhysicalHubNetworkRecoveryTests
{
    private const string Route = "/setup/network-status";
    private const string SavedUuid = "12345678-1234-1234-1234-123456789abc";
    private const string PendingUuid = "a2345678-1234-1234-1234-123456789abc";

    private sealed class Recovery : IPhysicalHubNetworkRecovery
    {
        public bool Enabled { get; set; } = true;
        public bool Hotspot { get; set; }
        public bool Disconnected { get; set; }
        public bool StateAvailable { get; set; } = true;
        public string HotspotState { get; set; } = "completed";
        public string ReturnState { get; set; } = "confirmed";
        public string? TransitionId { get; set; } = PendingUuid;
        public int Reads { get; private set; }
        public int StateReads { get; private set; }
        public bool Accept { get; set; } = true;
        public List<(string Action, string? Uuid)> Calls { get; } = [];
        public List<(string Ssid, string Password)> Credentials { get; } = [];
        public int QrReads { get; private set; }
        public Task<string?> ReadHotspotQrAsync(CancellationToken cancellationToken)
        {
            QrReads++;
            return Task.FromResult<string?>("WIFI:T:WPA;S:Fixture;P:fixturepassword;;");
        }
        public Task<bool> StageWifiAsync(string ssid, string password, CancellationToken cancellationToken)
        {
            Credentials.Add((ssid, password));
            return Task.FromResult(Accept);
        }

        public Task<NetworkStatusService.Snapshot> ReadAsync(CancellationToken cancellationToken)
        {
            Reads++;
            return Task.FromResult(new NetworkStatusService.Snapshot(
                "wlan0", Hotspot ? "InitiativeTracker-Recovery" : "Fixture Wi-Fi",
                Hotspot ? "10.84.0.1" : "192.168.4.1", true, true, [], null,
                [new("Fixture Wi-Fi", SavedUuid)], true));
        }

        public Task<PhysicalWebNetworkState?> ReadTransitionAsync(CancellationToken cancellationToken)
        {
            StateReads++;
            if (!StateAvailable) return Task.FromResult<PhysicalWebNetworkState?>(null);
            var deadline = DateTimeOffset.UtcNow.AddMinutes(3);
            return Task.FromResult<PhysicalWebNetworkState?>(new PhysicalWebNetworkState(
                Disconnected ? "--" : Hotspot ? "InitiativeTracker-Recovery" : "Fixture Wi-Fi",
                HotspotState, ReturnState, true, true,
                HotspotState == "pending" ? TransitionId : null,
                ReturnState == "pending" ? TransitionId : null,
                HotspotState == "pending" ? deadline : null,
                ReturnState == "pending" ? deadline : null,
                [new("Fixture Wi-Fi", SavedUuid)]));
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

    private static FormUrlEncodedContent Form(string token, string? uuid = null, string? transitionId = null)
    {
        var values = new Dictionary<string, string> { ["__RequestVerificationToken"] = token };
        if (uuid is not null) values["savedUuid"] = uuid;
        if (transitionId is not null) values["transitionId"] = transitionId;
        return new(values);
    }

    private static async Task<string> Follow(SecureAccessWebTests.Session screen, HttpResponseMessage response)
    {
        Assert.Equal(HttpStatusCode.Redirect, response.StatusCode);
        Assert.NotNull(response.Headers.Location);
        Assert.StartsWith(Route, response.Headers.Location!.ToString(), StringComparison.Ordinal);
        return await (await screen.Send(response.Headers.Location.ToString())).Content.ReadAsStringAsync();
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
        Assert.DoesNotContain("Keep private hotspot", html);
        var token = await screen.Token(Route);
        await Follow(screen, await screen.Send(Route + "?handler=BeginHotspot", Form(token)));
        Assert.Equal(("begin-hotspot", (string?)null), Assert.Single(recovery.Calls));

        recovery.Hotspot = true;
        recovery.HotspotState = "pending";
        html = await (await screen.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Keep private hotspot", html);
        Assert.Contains("Cancel hotspot switch", html);
        Assert.Contains(PendingUuid, html);
        Assert.Contains("Hotspot deadline", html);
        Assert.DoesNotContain("Connect to saved Wi-Fi", html);
        token = await screen.Token(Route);
        await Follow(screen, await screen.Send(Route + "?handler=ConfirmHotspot", Form(token, transitionId: PendingUuid)));

        recovery.HotspotState = "completed";
        html = await (await screen.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Connect to saved Wi-Fi", html);
        Assert.Contains(SavedUuid, html);
        token = await screen.Token(Route);
        await Follow(screen, await screen.Send(Route + "?handler=BeginReturn", Form(token, SavedUuid)));

        recovery.Hotspot = false;
        recovery.ReturnState = "pending";
        token = await screen.Token(Route);
        await Follow(screen, await screen.Send(Route + "?handler=ConfirmReturn", Form(token, transitionId: PendingUuid)));
        Assert.Equal(new (string, string?)[]
        {
            ("begin-hotspot", null), ("confirm-hotspot", PendingUuid),
            ("begin-return", SavedUuid), ("confirm-return", PendingUuid)
        }, recovery.Calls);
        // GET/refresh never resubmits a mutation.
        await screen.Send(Route);
        Assert.Equal(4, recovery.Calls.Count);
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
        Assert.Equal(0, recovery.StateReads);
        var token = await physical.Token(Route);
        var reads = recovery.StateReads;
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
        Assert.Equal(reads, recovery.StateReads);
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
            Assert.Contains("not available for the current connection", await Follow(physical, reply));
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
        Assert.Contains("controller refused", await Follow(physical, refused));
        Assert.Single(recovery.Calls);
        host.DeleteOnDispose();
    }

    [LinuxFact("Physical network handler integration uses the Linux HTTPS fixture.")]
    public async Task ExactCancellationRejectsStaleAndMissingTransitionIdentities()
    {
        var recovery = new Recovery { Hotspot = true, HotspotState = "pending" };
        using var host = Create(recovery);
        using var physical = host.Client(physical: true);
        var token = await physical.Token(Route);
        foreach (var wrong in new string?[] { null, SavedUuid, PendingUuid.ToUpperInvariant() })
        {
            var result = await physical.Send(Route + "?handler=CancelHotspot", Form(token, transitionId: wrong));
            Assert.Contains("not available", await Follow(physical, result));
        }
        await Follow(physical, await physical.Send(Route + "?handler=BeginReturn", Form(token, SavedUuid)));
        Assert.Empty(recovery.Calls);
        await Follow(physical, await physical.Send(Route + "?handler=CancelHotspot", Form(token, transitionId: PendingUuid)));
        recovery.HotspotState = "completed";
        recovery.ReturnState = "pending";
        recovery.Hotspot = false;
        await Follow(physical, await physical.Send(Route + "?handler=CancelReturn", Form(token, transitionId: PendingUuid)));
        Assert.Equal(new (string, string?)[] { ("cancel-hotspot", PendingUuid), ("cancel-return", PendingUuid) }, recovery.Calls);
        host.DeleteOnDispose();
    }

    [LinuxFact("Physical network handler integration uses the Linux HTTPS fixture.")]
    public async Task UnavailableExactStateNeverFallsBackAndDisconnectedRecoveryIsExplicit()
    {
        var recovery = new Recovery { Disconnected = true };
        using var host = Create(recovery);
        using var physical = host.Client(physical: true);
        var html = await (await physical.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Start private hotspot", html);
        Assert.DoesNotContain("Switch to private hotspot", html);
        var token = await physical.Token(Route);
        recovery.StateAvailable = false;
        html = await (await physical.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Exact network controller unavailable", html);
        Assert.DoesNotContain("Start private hotspot", html);
        await Follow(physical, await physical.Send(Route + "?handler=RecoverHotspot", Form(token)));
        Assert.Empty(recovery.Calls);
        recovery.StateAvailable = true;
        await Follow(physical, await physical.Send(Route + "?handler=RecoverHotspot", Form(token)));
        Assert.Equal(("recover-hotspot", (string?)null), Assert.Single(recovery.Calls));
        host.DeleteOnDispose();
    }

    [LinuxFact("Physical network handler integration uses the Linux HTTPS fixture.")]
    public async Task CredentialEntryAndQrRemainPhysicalAndDoNotEchoOrSwitch()
    {
        var recovery = new Recovery { Hotspot = true };
        using var host = Create(recovery);
        using var physical = host.Client(physical: true);
        using var remote = host.Client();
        using var legacy = host.Client(physical: true, http: true);
        const string secret = "NewFixturePass123";
        var html = await (await physical.Send(Route)).Content.ReadAsStringAsync();
        Assert.Contains("Save Wi-Fi (do not switch)", html);
        Assert.Contains("type=\"password\"", html);
        Assert.Contains("data-touch-keyboard", html);
        // Razor HTML-encodes attribute values (including the '+' in the
        // MIME type). Inspect the actual decoded image attribute, not an
        // unescaped substring of the raw response.
        var qr = System.Text.RegularExpressions.Regex.Match(html,
            @"<img\s+src=""([^""]+)""\s+alt=""Join the hub[^""]+private Wi-Fi""");
        Assert.True(qr.Success, "Physical Wi-Fi QR image is missing.");
        var qrSource = WebUtility.HtmlDecode(qr.Groups[1].Value);
        const string prefix = "data:image/svg+xml;base64,";
        Assert.StartsWith(prefix, qrSource, StringComparison.Ordinal);
        var svg = System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(qrSource[prefix.Length..]));
        var image = System.Xml.Linq.XDocument.Parse(svg);
        Assert.Equal("svg", image.Root?.Name.LocalName);
        Assert.NotEmpty(image.Root!.Elements());
        Assert.DoesNotContain("fixturepassword", svg);
        Assert.DoesNotContain("fixturepassword", html);
        var token = await physical.Token(Route);
        var reads = recovery.QrReads;
        var legacyHtml = await (await legacy.Send(Route)).Content.ReadAsStringAsync();
        Assert.DoesNotContain("data-touch-keyboard", legacyHtml);
        Assert.DoesNotContain("Join the hub's private Wi-Fi", WebUtility.HtmlDecode(legacyHtml));
        Assert.DoesNotContain("data:image/svg+xml;base64,", WebUtility.HtmlDecode(legacyHtml));
        Assert.Equal(HttpStatusCode.NotFound, (await remote.Send(Route)).StatusCode);
        Assert.Equal(reads, recovery.QrReads);
        FormUrlEncodedContent Credentials(string password) => new(new Dictionary<string, string>
        {
            ["__RequestVerificationToken"] = token, ["ssid"] = "Test network", ["password"] = password
        });
        foreach (var cookie in physical.Cookies)
        {
            remote.Cookies[cookie.Key] = cookie.Value;
            legacy.Cookies[cookie.Key] = cookie.Value;
        }
        Assert.Equal(HttpStatusCode.NotFound, (await remote.Send(Route + "?handler=StageWifi", Credentials(secret))).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await legacy.Send(Route + "?handler=StageWifi", Credentials(secret))).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await physical.Send(Route + "?handler=StageWifi", Credentials(secret), origin: false)).StatusCode);
        Assert.Empty(recovery.Credentials);

        var invalid = await Follow(physical, await physical.Send(Route + "?handler=StageWifi", Credentials("short")));
        Assert.Contains("valid network name", invalid);
        recovery.HotspotState = "pending";
        await Follow(physical, await physical.Send(Route + "?handler=StageWifi", Credentials(secret)));
        Assert.Empty(recovery.Credentials);
        recovery.HotspotState = "completed";
        var response = await physical.Send(Route + "?handler=StageWifi", Credentials(secret));
        Assert.DoesNotContain(secret, response.Headers.Location!.ToString());
        html = await Follow(physical, response);
        Assert.Contains("Wi-Fi saved without switching", html);
        Assert.DoesNotContain(secret, html);
        Assert.Equal(("Test network", secret), Assert.Single(recovery.Credentials));
        Assert.Empty(recovery.Calls);
        await physical.Send(Route);
        Assert.Single(recovery.Credentials);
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
