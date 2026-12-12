using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;

namespace InitiativeTracker.Web.Pages.Setup;

// Physical-only management. The native broker remains an independent fallback.
// Legacy local HTTP never obtains mutation authority or exact-state identities.
public sealed class NetworkStatusModel(IPhysicalHubNetworkRecovery recovery, ITrustedBrowserOrigin origin) : PageModel
{
    public NetworkStatusService.Snapshot Status { get; private set; } = null!;
    public PhysicalWebNetworkState? Transition { get; private set; }
    public bool CommandsEnabled => recovery.Enabled && PhysicalHubPageAccess.CanManage(HttpContext, origin);

    // Only a fixed non-secret result code survives the POST/Redirect/GET.
    // Reloading the result page never repeats a network operation.
    [TempData] public string? ResultCode { get; set; }
    public bool CommandSucceeded => ResultCode is "requested" or "completed";
    public string? CommandResult => ResultCode switch
    {
        "ineligible" => "This operation is not available for the current connection or transition. Refresh status and choose again.",
        "requested" => "Switch requested. Refresh to check the actual new connection and confirm it before the rollback deadline.",
        "completed" => "Operation acknowledged. Check the current connection below.",
        "refused" => "The network controller refused the operation or is unavailable. No success is assumed. Refresh status and allow any pending recovery to finish.",
        _ => null
    };

    private void Headers() => global::InitiativeTracker.Web.Infrastructure.SecureAccess.Headers(HttpContext);

    public async Task<IActionResult> OnGetAsync(CancellationToken cancellationToken)
    {
        Headers();
        if (!PhysicalHubPageAccess.CanRead(HttpContext, origin)) return NotFound();
        Status = await recovery.ReadAsync(cancellationToken);
        if (CommandsEnabled)
            Transition = await recovery.ReadTransitionAsync(cancellationToken);
        return Page();
    }

    public IActionResult OnPost() => BadRequest();

    public Task<IActionResult> OnPostBeginHotspotAsync(CancellationToken cancellationToken) =>
        ChangeAsync("begin-hotspot", null, cancellationToken);
    public Task<IActionResult> OnPostRecoverHotspotAsync(CancellationToken cancellationToken) =>
        ChangeAsync("recover-hotspot", null, cancellationToken);
    public Task<IActionResult> OnPostBeginReturnAsync(string? savedUuid, CancellationToken cancellationToken) =>
        ChangeAsync("begin-return", savedUuid, cancellationToken);
    public Task<IActionResult> OnPostConfirmHotspotAsync(string? transitionId, CancellationToken cancellationToken) =>
        ChangeAsync("confirm-hotspot", transitionId, cancellationToken);
    public Task<IActionResult> OnPostCancelHotspotAsync(string? transitionId, CancellationToken cancellationToken) =>
        ChangeAsync("cancel-hotspot", transitionId, cancellationToken);
    public Task<IActionResult> OnPostConfirmReturnAsync(string? transitionId, CancellationToken cancellationToken) =>
        ChangeAsync("confirm-return", transitionId, cancellationToken);
    public Task<IActionResult> OnPostCancelReturnAsync(string? transitionId, CancellationToken cancellationToken) =>
        ChangeAsync("cancel-return", transitionId, cancellationToken);

    private async Task<IActionResult> ChangeAsync(string action, string? identity, CancellationToken cancellationToken)
    {
        Headers();
        // Razor antiforgery applies before this handler. Check real transport
        // provenance and exact Origin before any controller read or mutation.
        if (!PhysicalHubPageAccess.CanRead(HttpContext, origin)) return NotFound();
        if (!CommandsEnabled || Request.Headers.Origin.Count != 1 ||
            Request.Headers.Origin.ToString() != origin.Origin)
            return StatusCode(403);

        var current = await recovery.ReadTransitionAsync(cancellationToken);
        if (current is null || !current.Allows(action, identity))
        {
            ResultCode = "ineligible";
            return RedirectToPage();
        }

        // The root controller rechecks the specific transition UUID and
        // actual target/deadline under its existing lock. No legacy fallback.
        var result = await recovery.RunAsync(action, identity, cancellationToken);
        ResultCode = result.Success
            ? action.StartsWith("begin-", StringComparison.Ordinal) ? "requested" : "completed"
            : "refused";
        return RedirectToPage();
    }
}
