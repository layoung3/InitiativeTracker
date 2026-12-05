using System.Net;
using System.Text.RegularExpressions;
using InitiativeTracker.Web.Data;
using InitiativeTracker.Web.Services;
using Microsoft.Extensions.DependencyInjection;
using static InitiativeTracker.Tests.SecureAccessWebTests;

namespace InitiativeTracker.Tests;

public sealed class PlayerEncounterPrivacyWebTests
{
    private static Task<HttpResponseMessage> Post(Session browser, string url, string token,
        params (string Key, string Value)[] fields) =>
        browser.Send(url, new FormUrlEncodedContent(
            fields.Select(f => new KeyValuePair<string, string>(f.Key, f.Value))
            .Append(new("__RequestVerificationToken", token))));

    [LinuxFact("Requires Linux trusted HTTPS and disposable EF migrations.")]
    public async Task CharacterOwnerCanEnterEncounterAndMaskHpFromDmAndDisplay()
    {
        using var host = new Host();
        using var dm = host.Client(); await dm.Bootstrap();
        var owner = AddPlayer(host);
        var other = AddPlayer(host);
        Guid id;
        using (var db = host.Factory.CreateDbContext())
        {
            var character = new PlayerCharacter
            {
                PlayerProfileId = owner.Profile, Name = "Privacy fixture",
                CurrentHp = 14, MaxHp = 20, TemporaryHp = 3,
                CreatedAtUtc = DateTime.UtcNow
            };
            db.Add(character);
            db.SaveChanges();
            id = character.Id;
        }
        using var player = host.Client();
        player.Legacy("Player", owner.Profile, owner.Player, owner.Credential);
        await Enroll(player, dm);
        using var stranger = host.Client();
        stranger.Legacy("Player", other.Profile, other.Player, other.Credential);
        await Enroll(stranger, dm);

        var url = $"/player/character/{id:D}";
        var before = await (await player.Send(url)).Content.ReadAsStringAsync();
        Assert.Contains("Join Combat", before);
        // Cookie auth redirects forbidden GETs to AccessDenied; verify
        // that the other player's character sheet content is not served.
        var forbiddenGet = await stranger.Send(url);
        Assert.True(forbiddenGet.StatusCode is HttpStatusCode.Redirect or HttpStatusCode.Forbidden);
        Assert.DoesNotContain("Join Combat", await forbiddenGet.Content.ReadAsStringAsync());
        Assert.Equal(HttpStatusCode.Forbidden, (await Post(stranger, url + "?handler=JoinEncounter",
            await stranger.Token("/player"), ("initiative", "50"))).StatusCode);

        Assert.Equal(HttpStatusCode.Redirect, (await Post(player, url + "?handler=JoinEncounter",
            await player.Token(url), ("initiative", "17"))).StatusCode);
        var state = host.App.Services.GetRequiredService<EncounterStateService>();
        var combatant = Assert.Single(state.CurrentEncounter.Combatants);
        Assert.Equal(id, combatant.PlayerCharacterId);
        Assert.Equal(owner.Profile, combatant.AssignedPlayerProfileId);
        Assert.Equal(17, combatant.Initiative);
        Assert.Equal(HttpStatusCode.Redirect, (await Post(player, url + "?handler=UpdateEncounterInitiative",
            await player.Token(url), ("initiative", "21"))).StatusCode);
        Assert.Equal(21, combatant.Initiative);

        Assert.Equal(HttpStatusCode.Redirect, (await Post(player, url + "?handler=SetHpPrivacy",
            await player.Token(url), ("hideHp", "true"))).StatusCode);
        using (var db = host.Factory.CreateDbContext())
            Assert.True(db.PlayerCharacters.Single(c => c.Id == id).HideHpFromDmAndDisplay);

        var publicState = Assert.Single(state.GetDisplayState().Combatants);
        Assert.Null(publicState.CurrentHp);
        Assert.Null(publicState.MaxHp);
        Assert.Null(publicState.TemporaryHp);
        var dmView = Assert.Single(state.GetDmVisibleEncounter().Combatants);
        Assert.Null(dmView.CurrentHp);
        Assert.Null(dmView.MaxHp);
        Assert.Equal(0, dmView.TemporaryHp);
        Assert.Equal(14, combatant.CurrentHp);
        Assert.Equal(3, combatant.TemporaryHp);
        var dmHtml = await (await dm.Send("/dm")).Content.ReadAsStringAsync();
        Assert.Contains("HP private to player", dmHtml);
        Assert.DoesNotContain("HP 14", dmHtml);

        var ownHtml = await (await player.Send(url)).Content.ReadAsStringAsync();
        Assert.Contains("Show HP to DM and display", ownHtml);
        Assert.Contains("14", ownHtml);

        Assert.Equal(HttpStatusCode.Forbidden, (await Post(stranger, url + "?handler=SetHpPrivacy",
            await stranger.Token("/player"), ("hideHp", "false"))).StatusCode);
        foreach (var handler in new[] { "AdjustHp", "SetHp", "SetTemporaryHp" })
        {
            var fields = handler switch
            {
                "AdjustHp" => new[] { ("id", combatant.Id.ToString()), ("amount", "-5") },
                "SetHp" => new[] { ("id", combatant.Id.ToString()), ("currentHp", "1") },
                _ => new[] { ("id", combatant.Id.ToString()), ("temporaryHp", "0") }
            };
            Assert.Equal(HttpStatusCode.Forbidden, (await Post(dm, "/dm?handler=" + handler,
                await dm.Token("/dm"), fields)).StatusCode);
        }
        // A forged pre-combat form carrying HP values may still set the
        // character's initiative/name, but MUST never affect hidden HP.
        Assert.Equal(HttpStatusCode.Redirect, (await Post(dm, "/dm?handler=UpdateCombatant",
            await dm.Token("/dm"),
            ("id", combatant.Id.ToString()), ("name", "DM Label"), ("initiative", "21"),
            ("currentHp", "1"), ("maxHp", "1"))).StatusCode);
        Assert.Equal("DM Label", combatant.Name);
        Assert.Equal(14, combatant.CurrentHp);
        Assert.Equal(20, combatant.MaxHp);
        Assert.Equal(3, combatant.TemporaryHp);

        Assert.Equal(HttpStatusCode.Redirect, (await Post(player, url + "?handler=SetHpPrivacy",
            await player.Token(url), ("hideHp", "false"))).StatusCode);
        publicState = Assert.Single(state.GetDisplayState().Combatants);
        Assert.Equal(14, publicState.CurrentHp);
        Assert.Equal(20, publicState.MaxHp);
        Assert.Equal(3, publicState.TemporaryHp);

        state.StartCombat();
        Assert.Equal(HttpStatusCode.Redirect, (await Post(player, url + "?handler=UpdateEncounterInitiative",
            await player.Token(url), ("initiative", "42"))).StatusCode);
        Assert.Equal(21, combatant.Initiative);
        var started = await (await player.Send(url)).Content.ReadAsStringAsync();
        Assert.DoesNotContain("Join Combat", started);
        Assert.Contains("Your Turn", started);
        host.DeleteOnDispose();
    }

    [LinuxFact("Requires Linux trusted browser HTTPS.")]
    public async Task DmLoopbackPageDoesNotShowHubSetupShortcut()
    {
        using var host = new Host();
        using var dm = host.Client(physical: true); await dm.Bootstrap();
        var html = await (await dm.Send("/dm")).Content.ReadAsStringAsync();
        Assert.DoesNotContain("title=\"Return to hub setup\"", html);
        Assert.Equal(HttpStatusCode.OK, (await dm.Send("/setup")).StatusCode);
        host.DeleteOnDispose();
    }
}
