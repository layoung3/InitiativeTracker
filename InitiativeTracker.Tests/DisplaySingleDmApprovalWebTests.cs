using System.Net;
using InitiativeTracker.Web.Data;
using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.Extensions.DependencyInjection;
using static InitiativeTracker.Tests.SecureAccessWebTests;

namespace InitiativeTracker.Tests;

public sealed class DisplaySingleDmApprovalWebTests
{
    private static Task<HttpResponseMessage> Post(Session session, string url, string token,
        params (string Name, string Value)[] fields) =>
        session.Send(url, new FormUrlEncodedContent(fields
            .Select(x => new KeyValuePair<string, string>(x.Name, x.Value))
            .Append(new("__RequestVerificationToken", token))));

    [LinuxFact("Requires trusted Linux HTTPS browser grants.")]
    public async Task OneSecureDmPairingApprovalAutomaticallyRemembersOnlyBoundDisplayBrowser()
    {
        using var host = new Host();
        using var dm = host.Client();
        await dm.Bootstrap();
        using var display = host.Client();

        var page = await display.Send("/display/pair");
        Assert.Equal(HttpStatusCode.OK, page.StatusCode);
        var html = await page.Content.ReadAsStringAsync();
        Assert.Contains("automatically remembers this browser for 30 days", html);
        Assert.DoesNotContain("RememberPreference", html);
        Assert.DoesNotContain("Save browser preference", html);
        Assert.Contains("Browser reference", html);
        Guid requestId;
        using (var db = host.Factory.CreateDbContext())
            requestId = db.DevicePairingRequests.Single().Id;
        Assert.NotNull(host.Access.DisplayPairingReference(requestId));

        // No grant until the DM acts, even with the request cookie.
        Assert.Equal(HttpStatusCode.Redirect, (await display.Send("/display")).StatusCode);
        Assert.DoesNotContain(host.Access.Grants(), g => g.Identity.Role == "Display");

        using var impostor = host.Client();
        await impostor.Token("/secure-access/manual");
        impostor.Cookies["InitiativeTracker.PairingRequest"] = display.Cookies["InitiativeTracker.PairingRequest"];
        Assert.NotEqual(display.Browser, impostor.Browser);

        var dmToken = await dm.Token("/dm/devices");
        var dmDecision = await Post(dm, "/dm/devices?handler=Approve", dmToken,
            ("id", requestId.ToString()));
        Assert.Equal(HttpStatusCode.Redirect, dmDecision.StatusCode);

        using var legacy = host.Client(http: true);
        legacy.Cookies["InitiativeTracker.PairingRequest"] = display.Cookies["InitiativeTracker.PairingRequest"];
        Assert.Equal(HttpStatusCode.Forbidden,
            (await legacy.Send("/display/pair?handler=Status")).StatusCode);
        using (var db = host.Factory.CreateDbContext())
            Assert.Equal("Approved", db.DevicePairingRequests.Single().Status);

        var stolenStatus = await impostor.Send("/display/pair?handler=Status");
        Assert.Equal(HttpStatusCode.Forbidden, stolenStatus.StatusCode);
        Assert.Equal(HttpStatusCode.Redirect, (await impostor.Send("/display")).StatusCode);

        var status = await display.Send("/display/pair?handler=Status");
        Assert.Equal(HttpStatusCode.OK, status.StatusCode);
        var result = await status.Content.ReadAsStringAsync();
        Assert.Contains("/display", result);
        Assert.DoesNotContain("/secure-access/wait", result);
        Assert.Equal(HttpStatusCode.OK, (await display.Send("/display")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await display.Send("/media/fixture")).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden,
            (await display.Send("/appearance/fixture", new FormUrlEncodedContent([]))).StatusCode);

        var displayGrants = host.Access.Grants().Where(g => g.Identity.Role == "Display").ToArray();
        var grant = Assert.Single(displayGrants);
        Assert.Equal(display.Browser, grant.Browser);
        var trust = Assert.Single(host.Access.Remembered(grant));
        Assert.Equal(grant.Identity, trust.Identity);
        Assert.Equal(display.Browser, trust.Browser);
        Assert.Equal(Origin, trust.Origin);
        Assert.Equal(host.Clock.GetUtcNow().AddDays(30), trust.Expires);
        Assert.Empty(host.Access.Remembered(dm.Host.Access.Grants().Single(g => g.Identity.Role == "DM")).Where(b => b.Identity.Role == "DM"));
        Assert.DoesNotContain(host.Access.PhysicalRequests(), x => x.Purpose == "enroll-display");

        // The consumed binding remains until expiry: a concurrent poll cannot
        // fall back to ordinary pairing while the registry claim is completing.
        Assert.False(host.Access.DisplayPairingAllowsClaim(requestId, display.Browser, Origin));
        Assert.False(host.Access.DisplayPairingAllowsClaim(requestId, impostor.Browser, Origin));
        Assert.False(host.Access.DisplayPairingAllowsClaim(requestId, null, null));

        // A second browser with the same pairing cookie cannot redeem again.
        var replay = await impostor.Send("/display/pair?handler=Status");
        Assert.DoesNotContain("approved",
            await replay.Content.ReadAsStringAsync());
        Assert.Equal(HttpStatusCode.Redirect, (await impostor.Send("/display")).StatusCode);
        host.DeleteOnDispose();
    }

    [LinuxFact("Requires trusted Linux HTTPS browser grants.")]
    public async Task PairingWithoutSecureDmIntentPreservesSeparateHubApproval()
    {
        using var host = new Host();
        using var dm = host.Client();
        await dm.Bootstrap();
        using var display = host.Client();
        await display.Send("/display/pair");
        Guid id;
        using (var db = host.Factory.CreateDbContext())
            id = db.DevicePairingRequests.Single().Id;
        // Simulates intent lost on restart, not missing device pairing permission.
        host.Access.CancelDisplayPairing(id);
        var token = await dm.Token("/dm/devices");
        Assert.Equal(HttpStatusCode.Redirect,
            (await Post(dm, "/dm/devices?handler=Approve", token, ("id", id.ToString()))).StatusCode);
        var result = await display.Send("/display/pair?handler=Status");
        Assert.Equal(HttpStatusCode.OK, result.StatusCode);
        Assert.Contains("/secure-access/wait", await result.Content.ReadAsStringAsync());
        // Legacy paired-display public page remains compatible, but no
        // private media/secure grant may be accessed without hub approval.
        Assert.Equal(HttpStatusCode.Forbidden, (await display.Send("/media/fixture")).StatusCode);
        Assert.DoesNotContain(host.Access.Grants(), g => g.Identity.Role == "Display");
        host.DeleteOnDispose();
    }
}
