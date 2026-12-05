using InitiativeTracker.Web.Data;
using InitiativeTracker.Web.Hubs;
using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;
using Microsoft.AspNetCore.SignalR;

namespace InitiativeTracker.Web.Pages.Dm;

[Authorize(Roles = "DM")]
public class DevicesModel : PageModel
{
    private readonly DeviceRegistryService _deviceRegistry;
    private readonly IHubContext<EncounterHub> _encounterHub;
    private readonly PlayerRegistryService _playerRegistry;
    private readonly GameSessionService _gameSession;
    private readonly EncounterStateService _encounterState;
    private readonly SecureAccessService _secureAccess;
    private readonly ITrustedBrowserOrigin _secureOrigin;

    public string? PairingBrowserReference(Guid id) =>
        _secureAccess.DisplayPairingReference(id);

    public DevicesModel(
    DeviceRegistryService deviceRegistry,
    PlayerRegistryService playerRegistry,
    GameSessionService gameSession,
    IHubContext<EncounterHub> encounterHub,
    EncounterStateService encounterState,
    SecureAccessService secureAccess,
    ITrustedBrowserOrigin secureOrigin)
    {
        _deviceRegistry = deviceRegistry;
        _playerRegistry = playerRegistry;
        _gameSession = gameSession;
        _encounterHub = encounterHub;
        _encounterState = encounterState;
        _secureAccess = secureAccess;
        _secureOrigin = secureOrigin;
    }

    public IReadOnlyList<DevicePairingRequest> PendingRequests
    { get; private set; } = [];

    public IReadOnlyList<RegisteredDevice> Displays
    { get; private set; } = [];

    public IReadOnlyList<PlayerConnection> Players
    { get; private set; } = [];

    public void OnGet()
    {
        LoadDevices();
    }

    public async Task<IActionResult> OnPostApproveAsync(Guid id)
    {
        var request = _deviceRegistry.GetPairingRequest(id);
        if (request is null || request.Status != "Pending" ||
            request.ExpiresAtUtc <= DateTime.UtcNow) return StatusCode(403);

        // This exact, already-bound browser is approved by the validated
        // secure DM grant in a single action. A lost binding falls back to
        // the old hub approval screen, never to unauthenticated display access.
        var bound = _secureOrigin.TrustedRequest(HttpContext) &&
            _secureAccess.DisplayPairingReference(id) is not null;
        if (bound)
        {
            var dm = await InitiativeTracker.Web.Infrastructure.SecureAccess.Current(HttpContext);
            if (dm is null || dm.Identity.Role != "DM") return StatusCode(403);
            try { _secureAccess.ApproveDisplayPairing(dm, id); }
            catch (SecureAccessDenied) { return StatusCode(403); }
            catch (SecureAccessUnavailable) { return StatusCode(503); }
        }
        try { _deviceRegistry.ApprovePairing(id); }
        catch
        {
            if (bound) _secureAccess.CancelDisplayPairing(id);
            throw;
        }

        return RedirectToPage();
    }

    public IActionResult OnPostReject(
        Guid id)
    {
        _deviceRegistry
            .RejectPairing(id);
        _secureAccess.CancelDisplayPairing(id);

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostForgetAsync(Guid id)
    {
        _deviceRegistry
            .ForgetDevice(id);

        await _encounterHub
            .Clients
            .Group(
                EncounterHub.GetDeviceGroup(
                    id))
            .SendAsync(
                "DeviceRevoked");

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostRemovePlayerAsync(Guid id)
    {
        var player =
            _playerRegistry.GetPlayer(id);

        _playerRegistry.RemovePlayer(id);

        if (player is not null)
        {
            _encounterState
                .ClearControllerAssignments(
                    player.PlayerProfileId);

            await _encounterHub
                .Clients
                .All
                .SendAsync(
                    "EncounterUpdated",
                    _encounterState
                        .GetDisplayState());
        }

        await _encounterHub
            .Clients
            .Group(
                EncounterHub.GetPlayerGroup(id))
            .SendAsync(
                "PlayerRemoved");

        return RedirectToPage();
    }

    public IActionResult OnPostRename(
        Guid id,
        string name)
    {
        _deviceRegistry
            .RenameDevice(
                id,
                name);

        return RedirectToPage();
    }

    private void LoadDevices()
    {
        PendingRequests =
            _deviceRegistry
                .GetPendingRequests();

        Displays =
            _deviceRegistry
                .GetTrustedDisplays();

        Players =
            _playerRegistry.GetActivePlayers(
                _gameSession
                    .CurrentSession
                    .SessionId);
    }
}