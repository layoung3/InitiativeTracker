using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using InitiativeTracker.Web.Data;
using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using QRCoder;
using static InitiativeTracker.Tests.SecureAccessWebTests;

namespace InitiativeTracker.Tests;

public sealed class SecureGameplayInvitationTests
{
    private sealed record OriginFixture(bool Enabled, string Origin) : ITrustedBrowserOrigin
    {
        public bool TrustedRequest(HttpContext context) => false;
        public bool Physical(HttpContext context) => false;
    }

    [LinuxFact("Uses the production service graph with disposable hub identity.")]
    public void BrowserInvitationsUseCanonicalOriginWithoutChangingLanDiscovery()
    {
        using var host = new Host();
        var identity = host.App.Services.GetRequiredService<HubIdentityService>();
        var config = new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?>
        {
            ["Tracker:PublicBaseUrl"] = "http://legacy-hub.local:5000",
            ["Tracker:UseFriendlyHostname"] = "true",
            ["Tracker:LanScheme"] = "http",
            ["Tracker:LanPort"] = "5000"
        }).Build();
        var request = new DefaultHttpContext().Request;
        request.Scheme = "http";
        request.Host = new HostString("untrusted-request-host.local", 5000);
        request.Headers["X-Forwarded-Host"] = "untrusted-forwarded-host.local";
        request.Headers["X-Forwarded-Proto"] = "https";
        foreach (var canonical in new[] { "https://hub.owner-domain.org", "https://hub.owner-domain.org:5445" })
        {
            var urls = new TrackerUrlService(config, identity, new OriginFixture(true, canonical));
            Assert.Equal("http://legacy-hub.local:5000", urls.GetBaseUrl(request));
            Assert.Equal($"http://{identity.MdnsHostName}:5000", urls.GetFriendlyBaseUrl());
            Assert.Equal(canonical, urls.GetBrowserBaseUrl(request));
            Assert.Equal(canonical + "/join", urls.GetManualJoinUrl(request));
            Assert.Equal(canonical + "/join?t=a%2Fb%2Bc", urls.GetPlayerJoinUrl(request, "a/b+c"));
        }
        var legacy = new TrackerUrlService(config, identity, new OriginFixture(false, "https://unused.owner-domain.org"));
        Assert.Equal("http://legacy-hub.local:5000/join", legacy.GetManualJoinUrl(request));
        host.DeleteOnDispose();
    }

    private static string Svg(string value)
    {
        using var data = QRCodeGenerator.GenerateQrCode(value, QRCodeGenerator.ECCLevel.Q);
        using var qr = new SvgQRCode(data);
        return qr.GetGraphic(8);
    }

    private static string ImageSvg(string html, string alt)
    {
        var match = Regex.Match(html, "<img\\s+src=\"([^\"]+)\"\\s+alt=\"" + Regex.Escape(alt) + "\"");
        Assert.True(match.Success, "Expected QR image missing.");
        var data = WebUtility.HtmlDecode(match.Groups[1].Value);
        const string prefix = "data:image/svg+xml;base64,";
        Assert.StartsWith(prefix, data, StringComparison.Ordinal);
        return Encoding.UTF8.GetString(Convert.FromBase64String(data[prefix.Length..]));
    }

    [LinuxFact("Uses trusted-HTTPS fixture and actual Razor QR endpoints.")]
    public async Task PhysicalSetupAndDmInviteAdvertiseSecureBrowserUrlsEvenFromLegacySetup()
    {
        using var host = new Host();
        using var physical = host.Client(physical: true);
        using var legacyPhysical = host.Client(physical: true, http: true);
        using var remote = host.Client();
        var session = host.App.Services.GetRequiredService<GameSessionService>().CurrentSession;
        var join = Origin + "/join?t=" + Uri.EscapeDataString(session.PlayerJoinToken);
        var display = Origin + "/display/connect?token=" + Uri.EscapeDataString(session.DisplayToken);
        foreach (var screen in new[] { physical, legacyPhysical })
        {
            var page = await screen.Send("/setup");
            Assert.Equal(HttpStatusCode.OK, page.StatusCode);
            var html = await page.Content.ReadAsStringAsync();
            Assert.Equal(Svg(join), ImageSvg(html, "Join this game as a player"));
            Assert.Equal(Svg(display), ImageSvg(html, "Connect a display device"));
            Assert.Equal(Svg(Origin + "/dm/network"), ImageSvg(html, "Open network status on your phone"));
            Assert.Contains(Origin, html);
            Assert.Contains("href=\"/display/connect?token=", html); // physical navigation remains local
            var qr = await screen.Send("/setup/dm-qr");
            Assert.Equal(HttpStatusCode.OK, qr.StatusCode);
            Assert.True(qr.Headers.CacheControl?.NoStore);
            using var generator = new QRCodeGenerator();
            using var data = generator.CreateQrCode(Origin + "/dm/login", QRCodeGenerator.ECCLevel.Q);
            using var png = new PngByteQRCode(data);
            Assert.Equal(png.GetGraphic(pixelsPerModule: 8), await qr.Content.ReadAsByteArrayAsync());
        }
        Assert.Equal(HttpStatusCode.NotFound, (await remote.Send("/setup")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await remote.Send("/setup/dm-qr")).StatusCode);
        using var dm = host.Client();
        await dm.Bootstrap();
        var invitation = WebUtility.HtmlDecode(await (await dm.Send("/dm/join")).Content.ReadAsStringAsync());
        Assert.Contains(join, invitation);
        Assert.Contains(Origin + "/join", invitation);
        var playerQr = await dm.Send("/join/qr");
        Assert.Equal(HttpStatusCode.OK, playerQr.StatusCode);
        Assert.True(playerQr.Headers.CacheControl?.NoStore);
        Assert.Equal(Svg(join), await playerQr.Content.ReadAsStringAsync());
        host.DeleteOnDispose();
    }

    private static FormUrlEncodedContent Form(string token, params (string Key, string Value)[] fields) =>
        new(fields.Select(x => new KeyValuePair<string, string>(x.Key, x.Value)).Append(new("__RequestVerificationToken", token)));

    private static async Task AssertLegacyRefusal(HttpResponseMessage response)
    {
        Assert.Equal((HttpStatusCode)426, response.StatusCode);
        Assert.Null(response.Headers.Location);
        Assert.True(response.Headers.CacheControl?.NoStore);
        Assert.Null(response.Content.Headers.ContentDisposition);
        Assert.Equal("text/html", response.Content.Headers.ContentType?.MediaType);
        var html = await response.Content.ReadAsStringAsync();
        Assert.Contains("Secure connection required", html);
        Assert.Contains("This action was not performed", html);
        Assert.Contains("href=\"" + Origin + "/join\"", html);
        Assert.Contains("href=\"" + Origin + "/dm/login\"", html);
        Assert.DoesNotContain("http://legacy-hub.local", html);
        Assert.DoesNotContain("fixture-do-not-echo", html);
    }

    [LinuxFact("Uses actual guarded DM/player/appearance routes and disposable character data.")]
    public async Task ReportedGameFailuresHaveExplicitRecoveryAndApprovedHttpsOperationsWork()
    {
        using var host = new Host();
        using var legacyDm = host.Client(http: true);
        using var legacyPlayer = host.Client(http: true);
        var owner = AddPlayer(host);
        Guid dmAddedId, selfAddedId;
        using (var db = host.Factory.CreateDbContext())
        {
            var first = new PlayerCharacter { PlayerProfileId = owner.Profile, Name = "DM addition fixture",
                CurrentHp = 14, MaxHp = 20, CreatedAtUtc = DateTime.UtcNow };
            var second = new PlayerCharacter { PlayerProfileId = owner.Profile, Name = "Self addition fixture",
                CurrentHp = 12, MaxHp = 18, CreatedAtUtc = DateTime.UtcNow };
            db.AddRange(first, second);
            db.SaveChanges();
            dmAddedId = first.Id;
            selfAddedId = second.Id;
        }
        legacyDm.Legacy("DM");
        legacyPlayer.Legacy("Player", owner.Profile, owner.Player, owner.Credential);
        var self = $"/player/character/{selfAddedId:D}";
        var editor = $"/appearance/character/{selfAddedId:D}";
        var state = host.App.Services.GetRequiredService<EncounterStateService>();
        var dmToken = await legacyDm.Token("/dm");
        var playerToken = await legacyPlayer.Token(self);
        Assert.Contains("Legacy connection:", await (await legacyPlayer.Send(self)).Content.ReadAsStringAsync());
        await AssertLegacyRefusal(await legacyDm.Send("/dm?handler=AddPlayerCharacter",
            Form(dmToken, ("characterId", dmAddedId.ToString()), ("unused", "fixture-do-not-echo"))));
        await AssertLegacyRefusal(await legacyPlayer.Send(self + "?handler=JoinEncounter", Form(playerToken, ("initiative", "17"))));
        await AssertLegacyRefusal(await legacyPlayer.Send(self + "?handler=UpdateEncounterInitiative", Form(playerToken, ("initiative", "21"))));
        await AssertLegacyRefusal(await legacyPlayer.Send(self + "?handler=SetHpPrivacy", Form(playerToken, ("hideHp", "true"))));
        await AssertLegacyRefusal(await legacyPlayer.Send(editor));
        Assert.Empty(state.CurrentEncounter.Combatants);
        using (var db = host.Factory.CreateDbContext())
            Assert.False(db.PlayerCharacters.Single(c => c.Id == selfAddedId).HideHpFromDmAndDisplay);

        // The fix is secure entry, not making protected actions legal over HTTP.
        using var dm = host.Client();
        await dm.Bootstrap();
        using var player = host.Client();
        player.Legacy("Player", owner.Profile, owner.Player, owner.Credential);
        await Enroll(player, dm);
        Assert.DoesNotContain("Legacy connection:", await (await player.Send(self)).Content.ReadAsStringAsync());
        Assert.Equal(HttpStatusCode.Redirect, (await dm.Send("/dm?handler=AddPlayerCharacter",
            Form(await dm.Token("/dm"), ("characterId", dmAddedId.ToString())))).StatusCode);
        Assert.Equal(HttpStatusCode.Redirect, (await player.Send(self + "?handler=JoinEncounter",
            Form(await player.Token(self), ("initiative", "17")))).StatusCode);
        Assert.Equal(2, state.CurrentEncounter.Combatants.Count);
        var combatant = state.CurrentEncounter.Combatants.Single(c => c.PlayerCharacterId == selfAddedId);
        Assert.Equal(owner.Profile, combatant.AssignedPlayerProfileId);
        Assert.Equal(17, combatant.Initiative);
        Assert.Equal(HttpStatusCode.Redirect, (await player.Send(self + "?handler=UpdateEncounterInitiative",
            Form(await player.Token(self), ("initiative", "21")))).StatusCode);
        Assert.Equal(21, combatant.Initiative);
        Assert.Equal(HttpStatusCode.Redirect, (await player.Send(self + "?handler=SetHpPrivacy",
            Form(await player.Token(self), ("hideHp", "true")))).StatusCode);
        Assert.Null(state.GetDisplayState().Combatants.Single(c => c.Id == combatant.Id).CurrentHp);
        Assert.Equal(HttpStatusCode.OK, (await player.Send(editor)).StatusCode);
        // Existing owner / CSRF / revocation tests remain unchanged.
        host.DeleteOnDispose();
    }
}
