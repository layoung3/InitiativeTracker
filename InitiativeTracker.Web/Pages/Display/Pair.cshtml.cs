using InitiativeTracker.Web.Data;
using InitiativeTracker.Web.Infrastructure;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;

namespace InitiativeTracker.Web.Pages.Display;

[AllowAnonymous]
public class PairModel : PageModel
{
    private const string PairingCookie =
        "InitiativeTracker.PairingRequest";

    private static readonly TimeSpan
        DisplayAuthenticationLifetime =
            TimeSpan.FromDays(
                365 * 5);

    private readonly DeviceRegistryService
        _deviceRegistry;

    private readonly GameSessionService _gameSession;
    private readonly ITrustedBrowserOrigin _secureOrigin;
    private readonly SecureAccessService _access;

    public string? PairingReference { get; private set; }
    public bool RememberRequested { get; private set; }

    public PairModel(DeviceRegistryService deviceRegistry, GameSessionService gameSession,
        ITrustedBrowserOrigin secureOrigin, SecureAccessService access)
    {
        _deviceRegistry = deviceRegistry;
        _gameSession = gameSession;
        _secureOrigin = secureOrigin;
        _access = access;
    }

    public DevicePairingRequest PairingRequest
    {
        get;
        private set;
    } = null!;

    public IActionResult OnGet()
    {
        if (User.IsInRole("Display"))
        {
            return RedirectToPage(
                "/Display/Index");
        }

        PairingRequest = GetOrCreateRequest();

        if (PairingRequest.Status == "Pending" && _secureOrigin.TrustedRequest(HttpContext) && !_secureOrigin.Physical(HttpContext))
        {
            var browser = Infrastructure.SecureAccess.Browser(HttpContext, create: true);
            if (browser is not null)
            {
                try
                {
                    _access.BindDisplayPairing(PairingRequest.Id, browser, _secureOrigin.Origin);
                    PairingReference = _access.DisplayPairingReference(PairingRequest.Id);
                    RememberRequested = _access.DisplayPairingRemembered(
                        PairingRequest.Id, browser, _secureOrigin.Origin);
                }
                catch (SecureAccessDenied)
                {
                    // Missing/stale binding: the existing secure hub approval is
                    // still required after ordinary DM pairing. No bypass.
                }
                catch (SecureAccessUnavailable) { /* secure approval remains fail-closed */ }
            }
        }

        return Page();
    }

    public async Task<IActionResult>
        OnGetStatusAsync()
    {
        if (!TryGetRequestId(
                out var requestId))
        {
            return new JsonResult(new
            {
                status = "missing"
            });
        }

        var request =
            _deviceRegistry
                .GetPairingRequest(
                    requestId);

        if (request is null)
        {
            return new JsonResult(new
            {
                status = "missing"
            });
        }

        if (request.ExpiresAtUtc <=
            DateTime.UtcNow)
        {
            return new JsonResult(new
            {
                status = "expired"
            });
        }

        if (request.Status ==
            "Rejected")
        {
            return new JsonResult(new
            {
                status = "rejected"
            });
        }

        if (request.Status ==
                "Approved" &&
            request.ApprovedDeviceId.HasValue)
        {
            // A stolen pairing-request cookie cannot consume another
            // browser's explicit DM preapproval.
            var trusted = _secureOrigin.TrustedRequest(HttpContext);
            var browser = trusted ? Infrastructure.SecureAccess.Browser(HttpContext) : null;
            if (!_access.DisplayPairingAllowsClaim(request.Id, browser, trusted ? _secureOrigin.Origin : null))
                return StatusCode(403);

            if (trusted && browser is not null)
            {
                (SecureGrant Grant, bool RememberRequested)? approved;
                try
                {
                    approved = _access.FinishApprovedDisplayPairing(
                        request.Id, browser, _secureOrigin.Origin, request.ApprovedDeviceId.Value);
                }
                catch (SecureAccessDenied) { return StatusCode(403); }
                catch (SecureAccessUnavailable) { return StatusCode(503); }
                if (approved is { } result)
                {
                    await Infrastructure.SecureAccess.SignIn(HttpContext, result.Grant);
                    if (result.RememberRequested)
                    {
                        _access.Remember(result.Grant, "Display browser");
                        Infrastructure.SecureAccess.ExtendRememberedBrowserCookie(HttpContext);
                    }
                    _deviceRegistry.MarkPairingClaimed(request.Id);
                    Response.Cookies.Delete(PairingCookie);
                    return new JsonResult(new { status = "approved", redirect = "/display" });
                }
            }

            // A pairing which was not previously bound to this exact browser
            // retains the separate secure hub authorization fallback.
            await DeviceAuthenticationService
                .SignInAsync(
                    HttpContext,
                    _gameSession.CurrentSession,
                    "Display",
                    request.ApprovedDeviceId,
                    DisplayAuthenticationLifetime);

            _deviceRegistry
                .MarkPairingClaimed(
                    request.Id);

            Response.Cookies.Delete(
                PairingCookie);

            return new JsonResult(new
            {
                status = "approved",
                redirect = _secureOrigin.TrustedRequest(HttpContext)
                    ? "/secure-access/wait?start=true" : "/display"
            });
        }

        return new JsonResult(new
        {
            status = "pending"
        });
    }

    public IActionResult OnPostRememberPreference(bool remember = false)
    {
        if (!_secureOrigin.TrustedRequest(HttpContext)) return StatusCode(426);
        if (Request.Headers.Origin.ToString() != _secureOrigin.Origin) return StatusCode(403);
        if (!TryGetRequestId(out var id) ||
            Infrastructure.SecureAccess.Browser(HttpContext) is not { } browser)
            return StatusCode(403);
        var pairing = _deviceRegistry.GetPairingRequest(id);
        if (pairing is null || pairing.Status != "Pending" || pairing.ExpiresAtUtc <= DateTime.UtcNow)
            return StatusCode(403);
        try
        {
            _access.SetDisplayPairingRemember(id, browser, _secureOrigin.Origin, remember);
            return RedirectToPage();
        }
        catch (SecureAccessDenied) { return StatusCode(403); }
        catch (SecureAccessUnavailable) { return StatusCode(503); }
    }

    public IActionResult OnPostRestart()
    {
        Response.Cookies.Delete(
            PairingCookie);

        return RedirectToPage();
    }

    private DevicePairingRequest
        GetOrCreateRequest()
    {
        if (TryGetRequestId(
                out var requestId))
        {
            var existing =
                _deviceRegistry
                    .GetPairingRequest(
                        requestId);

            if (existing is not null &&
                existing.ExpiresAtUtc >
                    DateTime.UtcNow &&
                existing.Status !=
                    "Rejected")
            {
                return existing;
            }
        }

        var request =
            _deviceRegistry
                .CreatePairingRequest();

        Response.Cookies.Append(
            PairingCookie,
            request.Id.ToString(),
            new CookieOptions
            {
                HttpOnly = true,
                SameSite =
                    SameSiteMode.Strict,

                Secure =
                    Request.IsHttps,

                Expires =
                    DateTimeOffset.UtcNow
                        .AddMinutes(10)
            });

        return request;
    }

    private bool TryGetRequestId(
        out Guid requestId)
    {
        var value =
            Request.Cookies[
                PairingCookie];

        return Guid.TryParse(
            value,
            out requestId);
    }
}