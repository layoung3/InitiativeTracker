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

/// <summary>Exact-state web protocol on the existing restricted application socket.</summary>
public interface IPhysicalHubNetworkRecovery
{
    bool Enabled { get; }
    Task<NetworkStatusService.Snapshot> ReadAsync(CancellationToken cancellationToken);
    Task<PhysicalWebNetworkState?> ReadTransitionAsync(CancellationToken cancellationToken) =>
        Task.FromResult<PhysicalWebNetworkState?>(null);
    Task<(bool Success, string Message)> RunAsync(string action, string? uuid, CancellationToken cancellationToken);
    Task<bool> StageWifiAsync(string ssid, string password, CancellationToken cancellationToken) =>
        Task.FromResult(false);
    Task<string?> ReadHotspotQrAsync(CancellationToken cancellationToken) =>
        Task.FromResult<string?>(null);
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

    public Task<PhysicalWebNetworkState?> ReadTransitionAsync(CancellationToken cancellationToken) =>
        Enabled ? bridge.ReadPhysicalStateAsync(cancellationToken) : Task.FromResult<PhysicalWebNetworkState?>(null);

    public Task<bool> StageWifiAsync(string ssid, string password, CancellationToken cancellationToken) =>
        Enabled && PhysicalWebNetworkState.ValidCredentials(ssid, password)
            ? bridge.StagePhysicalWifiAsync(ssid, password, cancellationToken) : Task.FromResult(false);

    public Task<string?> ReadHotspotQrAsync(CancellationToken cancellationToken) =>
        Enabled ? bridge.GetHotspotJoinQrAsync(cancellationToken) : Task.FromResult<string?>(null);

    public Task<(bool Success, string Message)> RunAsync(string action, string? uuid,
        CancellationToken cancellationToken)
    {
        if (!Enabled || action == "snapshot" || !PhysicalWebNetworkState.ValidRequest(action, uuid))
            return Task.FromResult((false, "Physical network command unavailable."));
        return bridge.RunPhysicalAsync(action, uuid, cancellationToken);
    }
}
