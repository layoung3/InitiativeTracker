using System.Net;
using InitiativeTracker.Web.Infrastructure;

namespace InitiativeTracker.Web.Services;

/// <summary>Local console authority is separate from browser grants and DM roles.</summary>
public static class PhysicalHubPageAccess
{
    private static bool BothLoopback(HttpContext context) =>
        context.Connection.RemoteIpAddress is IPAddress peer && IPAddress.IsLoopback(peer) &&
        context.Connection.LocalIpAddress is IPAddress local && IPAddress.IsLoopback(local);

    public static bool CanRead(HttpContext context, ITrustedBrowserOrigin origin) =>
        BothLoopback(context) && (!context.Request.IsHttps || origin.Physical(context));

    public static bool CanManage(HttpContext context, ITrustedBrowserOrigin origin) =>
        BothLoopback(context) && origin.Enabled && origin.Physical(context);
}

/// <summary>Only the existing restricted bridge is used. No new root commands or socket permissions.</summary>
public interface IPhysicalHubNetworkRecovery
{
    bool Enabled { get; }
    Task<NetworkStatusService.Snapshot> ReadAsync(CancellationToken cancellationToken);
    Task<(bool Success, string Message)> RunAsync(string action, string? uuid, CancellationToken cancellationToken);
}

public sealed class PhysicalHubNetworkRecovery(
    IConfiguration configuration, NetworkStatusService status, NetworkCommandBridge bridge)
    : IPhysicalHubNetworkRecovery
{
    // Independent opt-in until the physical recovery upgrade is qualified.
    public bool Enabled => bridge.Enabled &&
        configuration.GetValue<bool>("Tracker:PhysicalNetworkCommandsEnabled");

    public Task<NetworkStatusService.Snapshot> ReadAsync(CancellationToken cancellationToken) =>
        status.GetAsync(cancellationToken);

    public Task<(bool Success, string Message)> RunAsync(string action, string? uuid,
        CancellationToken cancellationToken)
    {
        if (!Enabled || action is not ("begin-hotspot" or "confirm-hotspot" or "begin-return" or "confirm-return"))
            return Task.FromResult((false, "Physical network command unavailable."));
        return bridge.RunAsync(action, uuid, cancellationToken);
    }
}
