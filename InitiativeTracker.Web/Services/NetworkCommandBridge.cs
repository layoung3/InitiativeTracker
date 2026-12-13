using System.Net.Sockets;
using System.Text;
using System.Text.Json;

namespace InitiativeTracker.Web.Services;

/// <summary>Restricted local Unix socket client. No sudo, shell or arbitrary commands.</summary>
public sealed class NetworkCommandBridge(IConfiguration configuration)
{
    private const string SocketPath = "/run/initiativetracker/network-bridge.sock";
    public bool Enabled => OperatingSystem.IsLinux() &&
        configuration.GetValue<bool>("Tracker:NetworkCommandsEnabled");

    /// <summary>
    /// Fetches an ephemeral Wi-Fi QR payload for the loopback-only physical Setup page.
    /// Never log, cache, or expose the returned value to remote web pages.
    /// </summary>
    public async Task<string?> GetHotspotJoinQrAsync(CancellationToken cancellationToken)
    {
        if (!Enabled) return null;
        try
        {
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            deadline.CancelAfter(TimeSpan.FromSeconds(5));
            using var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(SocketPath), deadline.Token);
            using var stream = new NetworkStream(socket, ownsSocket: false);
            await stream.WriteAsync(Encoding.UTF8.GetBytes("{\"action\":\"hotspot-join-qr\",\"uuid\":null}\n"), deadline.Token);
            using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
            var reply = await reader.ReadLineAsync(deadline.Token);
            if (reply is null || reply.Length > 1024) return null;
            using var doc = JsonDocument.Parse(reply);
            if (!doc.RootElement.TryGetProperty("ok", out var ok) || ok.ValueKind != JsonValueKind.True ||
                !doc.RootElement.TryGetProperty("wifiQr", out var data) || data.ValueKind != JsonValueKind.String)
                return null;
            var payload = data.GetString();
            return payload is { Length: > 0 and < 400 } && payload.StartsWith("WIFI:T:WPA;", StringComparison.Ordinal) ? payload : null;
        }
        catch (Exception ex) when (ex is SocketException or IOException or OperationCanceledException or JsonException or InvalidOperationException)
        {
            return null;
        }
    }

    public async Task<(bool Success, string Message)> ProvisionAsync(
        string ssid, string password, CancellationToken cancellationToken)
    {
        if (!Enabled) return (false, "Network commands are disabled by the Pi administrator.");
        if (string.IsNullOrWhiteSpace(ssid) || Encoding.UTF8.GetByteCount(ssid) > 32 ||
            string.IsNullOrEmpty(password) || Encoding.UTF8.GetByteCount(password) is < 8 or > 63)
            return (false, "Invalid Wi-Fi name or WPA password.");
        try
        {
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            deadline.CancelAfter(TimeSpan.FromSeconds(30));
            using var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(SocketPath), deadline.Token);
            using var stream = new NetworkStream(socket, ownsSocket: false);
            var request = JsonSerializer.Serialize(new { action = "provision-wifi", uuid = new { ssid, password } });
            await stream.WriteAsync(Encoding.UTF8.GetBytes(request + "\n"), deadline.Token);
            using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
            var reply = await reader.ReadLineAsync(deadline.Token);
            if (reply is null || reply.Length > 1024) return (false, "Invalid provisioning response.");
            using var doc = JsonDocument.Parse(reply);
            if (!doc.RootElement.TryGetProperty("ok", out var ok) ||
                ok.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
                return (false, "Invalid provisioning response.");
            return ok.GetBoolean()
                ? (true, "Wi-Fi connection saved. If you are on the private hotspot, select the new saved connection below to switch with rollback protection.")
                : (false, "Wi-Fi provisioning failed. Check the root bridge journal (credentials are not logged).");
        }
        catch (Exception ex) when (ex is SocketException or IOException or OperationCanceledException or JsonException or InvalidOperationException)
        {
            return (false, "Secure network bridge unavailable or timed out.");
        }
    }

    public async Task<(bool Success, string Message)> RotateHotspotPasswordAsync(
        string password, CancellationToken cancellationToken)
    {
        if (!Enabled) return (false, "Network commands are disabled by the Pi administrator.");
        if (string.IsNullOrEmpty(password) || Encoding.UTF8.GetByteCount(password) is < 8 or > 63 ||
            password.Any(ch => ch < 32 || ch > 126))
            return (false, "Use 8–63 printable ASCII characters for the hotspot password.");
        try
        {
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            deadline.CancelAfter(TimeSpan.FromSeconds(30));
            using var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(SocketPath), deadline.Token);
            using var stream = new NetworkStream(socket, ownsSocket: false);
            var request = JsonSerializer.Serialize(new { action = "rotate-hotspot-password", uuid = new { password } });
            await stream.WriteAsync(Encoding.UTF8.GetBytes(request + "\n"), deadline.Token);
            using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
            var reply = await reader.ReadLineAsync(deadline.Token);
            if (reply is null || reply.Length > 1024) return (false, "Invalid network bridge response.");
            using var doc = JsonDocument.Parse(reply);
            if (!doc.RootElement.TryGetProperty("ok", out var ok) ||
                ok.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
                return (false, "Invalid network bridge response.");
            return ok.GetBoolean()
                ? (true, "Private hotspot password updated. The new password and physical Wi-Fi QR will apply on the next hotspot activation.")
                : (false, "Password update refused or failed. The hotspot must be inactive, with no pending network transition. Check the root broker journal.");
        }
        catch (Exception ex) when (ex is SocketException or IOException or OperationCanceledException or JsonException or InvalidOperationException)
        {
            return (false, "Secure network bridge unavailable or timed out.");
        }
    }

    public async Task<(bool Success, string Message)> RunAsync(
        string action, string? uuid, CancellationToken cancellationToken)
    {
        if (!Enabled) return (false, "Network commands are not enabled for this deployment.");
        if (action is not ("status" or "begin-return" or "confirm-return" or "begin-hotspot" or "confirm-hotspot" or "provision-wifi"))
            return (false, "Unsupported network action.");
        if (action == "begin-return" && !Guid.TryParseExact(uuid, "D", out _))
            return (false, "Choose a valid saved Wi-Fi connection.");
        if (action != "begin-return" && action != "provision-wifi" && uuid is not null)
            return (false, "Unexpected connection identifier.");
        try
        {
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            deadline.CancelAfter(TimeSpan.FromSeconds(45));
            using var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(SocketPath), deadline.Token);
            using var stream = new NetworkStream(socket, ownsSocket: false);
            var request = JsonSerializer.Serialize(new { action, uuid });
            await stream.WriteAsync(Encoding.UTF8.GetBytes(request + "\n"), deadline.Token);
            using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
            var reply = await reader.ReadLineAsync(deadline.Token);
            if (reply is null || reply.Length > 1024) return (false, "Invalid network bridge response.");
            using var doc = JsonDocument.Parse(reply);
            if (!doc.RootElement.TryGetProperty("ok", out var ok) ||
                ok.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
                return (false, "Invalid network bridge response.");
            return ok.GetBoolean()
                ? (true, action == "begin-return"
                    ? "Switch requested. Join the saved Wi-Fi and confirm within 3 minutes; otherwise the hotspot should be restored."
                    : action == "begin-hotspot"
                    ? "Private Wi-Fi switch requested. Join the InitiativeTracker hotspot and confirm within 3 minutes; otherwise the previous Wi-Fi will be attempted."
                    : "Network operation accepted.")
                : (false, "Network command was refused. Check the Pi bridge service journal.");
        }
        catch (Exception ex) when (ex is SocketException or IOException or OperationCanceledException or JsonException or InvalidOperationException)
        {
            return (false, "Network bridge is unavailable or timed out.");
        }
    }

    // The versioned exact-state protocol has no fallback to legacy mutations.
    // Its additional root-side gate is independent from this app configuration.
    public async Task<PhysicalWebNetworkState?> ReadPhysicalStateAsync(CancellationToken cancellationToken)
    {
        using var response = await PhysicalRequestAsync("snapshot", null, TimeSpan.FromSeconds(55), cancellationToken);
        return response is null ? null : PhysicalWebNetworkState.Parse(response.RootElement);
    }

    public async Task<(bool Success, string Message)> RunPhysicalAsync(
        string action, string? identity, CancellationToken cancellationToken)
    {
        if (action == "snapshot" || !PhysicalWebNetworkState.ValidRequest(action, identity))
            return (false, "Invalid physical network operation.");
        using var response = await PhysicalRequestAsync(action, identity, TimeSpan.FromSeconds(125), cancellationToken);
        if (response is null) return (false, "Physical controller unavailable.");
        var reply = response.RootElement;
        if (reply.ValueKind != JsonValueKind.Object ||
            !reply.TryGetProperty("ok", out var ok) || ok.ValueKind != JsonValueKind.True)
            return (false, "Physical controller refused the operation.");
        if (action.StartsWith("begin-", StringComparison.Ordinal) &&
            (!reply.TryGetProperty("requested", out var requested) || requested.ValueKind != JsonValueKind.True))
            return (false, "Switch receipt unavailable.");
        return (true, "Physical controller acknowledged the operation.");
    }

    public async Task<bool> StagePhysicalWifiAsync(string ssid, string password, CancellationToken cancellationToken)
    {
        if (!Enabled || !PhysicalWebNetworkState.ValidCredentials(ssid, password)) return false;
        var request = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(new
        {
            action = "physical-v1-stage-wifi", uuid = new { ssid, password }
        }) + "\n");
        try
        {
            using var response = await PhysicalExchangeAsync(request, TimeSpan.FromSeconds(65), cancellationToken);
            if (response is null) return false;
            var reply = response.RootElement;
            return reply.ValueKind == JsonValueKind.Object &&
                reply.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.True &&
                reply.TryGetProperty("saved", out var saved) && saved.ValueKind == JsonValueKind.True &&
                reply.TryGetProperty("uuid", out var uuid) && uuid.ValueKind == JsonValueKind.String &&
                PhysicalWebNetworkState.CanonicalId(uuid.GetString());
        }
        finally
        {
            // Best effort cleanup of the temporary serialized request buffer.
            System.Security.Cryptography.CryptographicOperations.ZeroMemory(request);
        }
    }

    private Task<JsonDocument?> PhysicalRequestAsync(
        string action, string? identity, TimeSpan timeout, CancellationToken cancellationToken)
    {
        if (!Enabled || !PhysicalWebNetworkState.ValidRequest(action, identity))
            return Task.FromResult<JsonDocument?>(null);
        var request = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(new { action = "physical-v1-" + action, uuid = identity }) + "\n");
        return PhysicalExchangeAsync(request, timeout, cancellationToken);
    }

    private async Task<JsonDocument?> PhysicalExchangeAsync(
        byte[] request, TimeSpan timeout, CancellationToken cancellationToken)
    {
        if (!Enabled || request.Length > 1025) return null;
        try
        {
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            deadline.CancelAfter(timeout);
            using var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(SocketPath), deadline.Token);
            using var stream = new NetworkStream(socket, ownsSocket: false);
            await stream.WriteAsync(request, deadline.Token);

            // Bounded newline frame; reject a malformed/oversized response rather
            // than truncate it or let a StreamReader allocate an unbounded line.
            using var bytes = new MemoryStream();
            var buffer = new byte[4096];
            while (true)
            {
                var count = await stream.ReadAsync(buffer.AsMemory(), deadline.Token);
                if (count == 0) return null;
                var line = Array.IndexOf(buffer, (byte)'\n', 0, count);
                if (line >= 0 && line != count - 1) return null;
                var length = line < 0 ? count : line;
                if (bytes.Length + length > 32767) return null;
                bytes.Write(buffer, 0, length);
                if (line >= 0) return JsonDocument.Parse(bytes.ToArray());
            }
        }
        catch (Exception ex) when (ex is SocketException or IOException or OperationCanceledException
            or JsonException or InvalidOperationException)
        {
            // No automatic retry of a command: its outcome may be uncertain.
            return null;
        }
    }

}
