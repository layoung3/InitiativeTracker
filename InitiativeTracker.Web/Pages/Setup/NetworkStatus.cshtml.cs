using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;
using QRCoder;
using System.Text;

namespace InitiativeTracker.Web.Pages.Setup;

// Physical-only management. The native broker remains an independent fallback.
// Legacy local HTTP never obtains mutation authority or exact-state identities.
public sealed class NetworkStatusModel(IPhysicalHubNetworkRecovery recovery, ITrustedBrowserOrigin origin) : PageModel
{
    public NetworkStatusService.Snapshot Status { get; private set; } = null!;
    public PhysicalWebNetworkState? Transition { get; private set; }
    public string? HotspotQrDataUri { get; private set; }
    public bool CommandsEnabled => recovery.Enabled && PhysicalHubPageAccess.CanManage(HttpContext, origin);

    // Only a fixed non-secret result code survives the POST/Redirect/GET.
    // Reloading the result page never repeats a network operation.
    [TempData] public string? ResultCode { get; set; }
    public bool CommandSucceeded => ResultCode is "requested" or "completed" or "saved";
    public string? CommandResult => ResultCode switch
    {
        "ineligible" => "This operation is not available for the current connection or transition. Refresh status and choose again.",
        "requested" => "Switch requested. Refresh to check the actual new connection and confirm it before the rollback deadline.",
        "completed" => "Operation acknowledged. Check the current connection below.",
        "saved" => "Wi-Fi saved without switching. Choose the new profile from Saved Wi-Fi networks.",
        "invalid-credentials" => "Enter a valid network name and WPA-Personal password. The password was discarded.",
        "save-unconfirmed" => "The profile was not acknowledged. Check the saved network list before trying again.",
        "refused" => "The network controller refused the operation or is unavailable. No success is assumed. Refresh status and allow any pending recovery to finish.",
        _ => null
    };

    private void Headers()
    {
        global::InitiativeTracker.Web.Infrastructure.SecureAccess.Headers(HttpContext);
        // Only this physical page embeds the locally generated Wi-Fi QR.
        Response.Headers["Content-Security-Policy"] =
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'";
    }

    private IActionResult? AuthorizeChange()
    {
        Headers();
        if (!PhysicalHubPageAccess.CanRead(HttpContext, origin)) return NotFound();
        if (!CommandsEnabled || Request.Headers.Origin.Count != 1 ||
            Request.Headers.Origin.ToString() != origin.Origin) return StatusCode(403);
        return null;
    }

    public async Task<IActionResult> OnGetAsync(CancellationToken cancellationToken)
    {
        Headers();
        if (!PhysicalHubPageAccess.CanRead(HttpContext, origin)) return NotFound();
        Status = await recovery.ReadAsync(cancellationToken);
        if (CommandsEnabled)
        {
            Transition = await recovery.ReadTransitionAsync(cancellationToken);
            if (Transition is not null)
            {
                var payload = await recovery.ReadHotspotQrAsync(cancellationToken);
                if (payload is { Length: > 0 and < 400 } && payload.StartsWith("WIFI:T:WPA;", StringComparison.Ordinal))
                {
                    using var qrData = QRCodeGenerator.GenerateQrCode(payload, QRCodeGenerator.ECCLevel.Q);
                    using var qr = new SvgQRCode(qrData);
                    HotspotQrDataUri = "data:image/svg+xml;base64," +
                        Convert.ToBase64String(Encoding.UTF8.GetBytes(qr.GetGraphic(8)));
                }
            }
        }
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

    public async Task<IActionResult> OnPostStageWifiAsync(string? ssid, string? password, CancellationToken cancellationToken)
    {
        if (AuthorizeChange() is { } denied) return denied;
        // The secret is never returned in HTML, stored in TempData/session,
        // put in a URL or logged by this page. No automatic resubmission.
        if (!ModelState.IsValid || !PhysicalWebNetworkState.ValidCredentials(ssid, password))
        {
            ResultCode = "invalid-credentials";
            return RedirectToPage();
        }
        var current = await recovery.ReadTransitionAsync(cancellationToken);
        if (current?.CanStageWifi != true)
        {
            ResultCode = "ineligible";
            return RedirectToPage();
        }
        ResultCode = await recovery.StageWifiAsync(ssid!, password!, cancellationToken)
            ? "saved" : "save-unconfirmed";
        return RedirectToPage();
    }

    private async Task<IActionResult> ChangeAsync(string action, string? identity, CancellationToken cancellationToken)
    {
        // Razor antiforgery applies before this handler.
        if (AuthorizeChange() is { } denied) return denied;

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
