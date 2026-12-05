using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;

namespace InitiativeTracker.Web.Pages.Setup;

// Physical-only management, independently opted in. Legacy local HTTP remains
// a read-only escape hatch and does not confer network or secure-feature authority.
public sealed class NetworkStatusModel(IPhysicalHubNetworkRecovery recovery, ITrustedBrowserOrigin origin) : PageModel
{
    public NetworkStatusService.Snapshot Status { get; private set; } = null!;
    public bool CommandsEnabled => recovery.Enabled && PhysicalHubPageAccess.CanManage(HttpContext, origin);
    public string? CommandResult { get; private set; }
    public bool CommandSucceeded { get; private set; }
    public bool IsHotspot => Status.Connection == "InitiativeTracker-Recovery";

    private void Headers()
    {
        Response.Headers.CacheControl = "no-store, private";
        Response.Headers.Pragma = "no-cache";
        Response.Headers["Referrer-Policy"] = "same-origin";
        Response.Headers["X-Content-Type-Options"] = "nosniff";
        Response.Headers["X-Frame-Options"] = "DENY";
        Response.Headers["Content-Security-Policy"] =
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'";
    }

    public async Task<IActionResult> OnGetAsync(CancellationToken cancellationToken)
    {
        Headers();
        if (!PhysicalHubPageAccess.CanRead(HttpContext, origin)) return NotFound();
        Status = await recovery.ReadAsync(cancellationToken);
        return Page();
    }

    public IActionResult OnPost() => BadRequest();

    public Task<IActionResult> OnPostBeginHotspotAsync(CancellationToken cancellationToken) =>
        ChangeAsync("begin-hotspot", null, cancellationToken);
    public Task<IActionResult> OnPostConfirmHotspotAsync(CancellationToken cancellationToken) =>
        ChangeAsync("confirm-hotspot", null, cancellationToken);
    public Task<IActionResult> OnPostBeginReturnAsync(string? savedUuid, CancellationToken cancellationToken) =>
        ChangeAsync("begin-return", savedUuid, cancellationToken);
    public Task<IActionResult> OnPostConfirmReturnAsync(CancellationToken cancellationToken) =>
        ChangeAsync("confirm-return", null, cancellationToken);

    // Razor Pages antiforgery validation applies to every POST. Check actual
    // connection provenance and exact Origin before reading state or invoking
    // any bridge operation; neither a DM cookie nor forwarded headers suffice.
    private async Task<IActionResult> ChangeAsync(string action, string? uuid, CancellationToken cancellationToken)
    {
        Headers();
        if (!PhysicalHubPageAccess.CanRead(HttpContext, origin)) return NotFound();
        if (!CommandsEnabled || Request.Headers.Origin.Count != 1 ||
            Request.Headers.Origin.ToString() != origin.Origin)
            return StatusCode(403);

        Status = await recovery.ReadAsync(cancellationToken);
        var eligible = action switch
        {
            "begin-hotspot" => !IsHotspot && Status.IsConnected &&
                Status.Connection is not ("Unavailable" or "--" or ""),
            "begin-return" => IsHotspot && Guid.TryParseExact(uuid, "D", out _) &&
                Status.SavedNetworks.Any(x => string.Equals(x.Uuid, uuid, StringComparison.OrdinalIgnoreCase)),
            "confirm-hotspot" => IsHotspot && Status.IsConnected,
            "confirm-return" => !IsHotspot && Status.IsConnected &&
                Status.Connection is not ("Unavailable" or "--" or ""),
            _ => false
        };
        if (!eligible)
        {
            CommandResult = "This operation is not available for the current connection. Refresh status and choose an eligible saved network.";
            return Page();
        }

        // The existing root controllers remain responsible for durable journals,
        // timer gates, eligible profiles, and target/deadline confirmation.
        var result = await recovery.RunAsync(action, uuid, cancellationToken);
        CommandSucceeded = result.Success;
        CommandResult = result.Success
            ? action.StartsWith("begin-", StringComparison.Ordinal)
                ? "Switch requested. Check the new connection, refresh status, and confirm within three minutes. Otherwise the existing recovery timer will attempt rollback."
                : "Confirmation command completed. Refresh status to verify the active connection."
            : "The network controller refused the operation or is unavailable. No success is assumed; refresh status and allow any pending recovery to finish.";
        Status = await recovery.ReadAsync(cancellationToken);
        return Page();
    }
}
