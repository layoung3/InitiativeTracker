using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using InitiativeTracker.Web.Infrastructure;

namespace InitiativeTracker.Web.Services;

public class TrackerUrlService
{
    private readonly IConfiguration
        _configuration;

    private readonly HubIdentityService
        _hubIdentity;

    private readonly ITrustedBrowserOrigin _browserOrigin;

    public TrackerUrlService(
        IConfiguration configuration,
        HubIdentityService hubIdentity,
        ITrustedBrowserOrigin browserOrigin)
    {
        _configuration =
            configuration;

        _hubIdentity =
            hubIdentity;

        _browserOrigin = browserOrigin;
    }


    public string GetBaseUrl(
        HttpRequest request)
    {
        var configured =
            _configuration[
                "Tracker:PublicBaseUrl"];

        if (!string.IsNullOrWhiteSpace(
                configured))
        {
            return configured
                .Trim()
                .TrimEnd('/');
        }


        /*
         * On the appliance, the OS will advertise the hub's
         * persistent hostname through mDNS/Avahi. Until that
         * layer is enabled, development continues to use the
         * detected LAN IPv4 address.
         */
        if (_configuration
                .GetValue<bool>(
                    "Tracker:UseFriendlyHostname"))
        {
            return BuildFriendlyBaseUrl();
        }


        /*
         * If the request already arrived through a LAN hostname
         * or LAN IP, keep using that exact address.
         */
        if (!IsLoopbackHost(
                request.Host.Host))
        {
            return
                $"{request.Scheme}://{request.Host}";
        }


        /*
         * Development commonly opens the DM UI as localhost.
         * A QR code containing localhost would point the player's
         * phone back at the phone itself, so replace it with the
         * hub's best LAN IPv4 address.
         */
        var lanAddress =
            FindPreferredLanAddress();

        if (lanAddress is null)
        {
            return
                $"{request.Scheme}://{request.Host}";
        }


        var scheme =
            _configuration[
                "Tracker:LanScheme"];

        if (string.IsNullOrWhiteSpace(
                scheme))
        {
            scheme =
                "http";
        }


        var configuredPort =
            _configuration
                .GetValue<int?>(
                    "Tracker:LanPort");

        var port =
            configuredPort ??
            request.Host.Port;


        var builder =
            new UriBuilder(
                scheme,
                lanAddress.ToString());

        if (port.HasValue &&
            !IsDefaultPort(
                scheme,
                port.Value))
        {
            builder.Port =
                port.Value;
        }

        return builder
            .Uri
            .GetLeftPart(
                UriPartial.Authority)
            .TrimEnd('/');
    }


    /// <summary>
    /// Browser invitations must use the configured trusted origin whenever
    /// browser TLS is commissioned. The LAN discovery/base URL is deliberately
    /// unchanged for compatibility. Never derive HTTPS authority from Host or
    /// forwarded headers, or silently fall back to HTTP during a TLS outage.
    /// </summary>
    public string GetBrowserBaseUrl(HttpRequest request) =>
        _browserOrigin.Enabled ? _browserOrigin.Origin.TrimEnd('/') : GetBaseUrl(request);


    public string GetPlayerJoinUrl(
        HttpRequest request,
        string token)
    {
        var baseUrl =
            GetBrowserBaseUrl(request);

        return
            $"{baseUrl}/join?t=" +
            Uri.EscapeDataString(token);
    }


    public string GetManualJoinUrl(
        HttpRequest request)
    {
        return
            $"{GetBrowserBaseUrl(request)}/join";
    }


    public string GetFriendlyBaseUrl()
    {
        return BuildFriendlyBaseUrl();
    }


    private string BuildFriendlyBaseUrl()
    {
        var scheme =
            _configuration[
                "Tracker:LanScheme"];

        if (string.IsNullOrWhiteSpace(
                scheme))
        {
            scheme =
                "http";
        }


        var port =
            _configuration
                .GetValue<int?>(
                    "Tracker:LanPort");


        var builder =
            new UriBuilder(
                scheme,
                _hubIdentity.MdnsHostName);

        if (port.HasValue &&
            !IsDefaultPort(
                scheme,
                port.Value))
        {
            builder.Port =
                port.Value;
        }

        return builder
            .Uri
            .GetLeftPart(
                UriPartial.Authority)
            .TrimEnd('/');
    }


    private static bool IsLoopbackHost(
        string host)
    {
        if (string.IsNullOrWhiteSpace(
                host))
        {
            return true;
        }

        if (string.Equals(
                host,
                "localhost",
                StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }

        if (IPAddress.TryParse(
                host,
                out var address))
        {
            return IPAddress.IsLoopback(
                address);
        }

        return false;
    }


    private static IPAddress?
        FindPreferredLanAddress()
    {
        var candidates =
            new List<
                (IPAddress Address, int Score)>();

        foreach (var networkInterface
                 in NetworkInterface
                     .GetAllNetworkInterfaces())
        {
            if (networkInterface
                    .OperationalStatus !=
                OperationalStatus.Up)
            {
                continue;
            }

            if (networkInterface
                    .NetworkInterfaceType is
                NetworkInterfaceType.Loopback
                or NetworkInterfaceType.Tunnel)
            {
                continue;
            }

            IPInterfaceProperties properties;

            try
            {
                properties =
                    networkInterface
                        .GetIPProperties();
            }
            catch (NetworkInformationException)
            {
                continue;
            }


            var hasGateway =
                properties
                    .GatewayAddresses
                    .Any(
                        gateway =>
                            gateway.Address
                                .AddressFamily ==
                            AddressFamily.InterNetwork &&
                            !gateway.Address.Equals(
                                IPAddress.Any));


            foreach (var unicast
                     in properties
                         .UnicastAddresses)
            {
                var address =
                    unicast.Address;

                if (address.AddressFamily !=
                        AddressFamily.InterNetwork ||
                    IPAddress.IsLoopback(
                        address) ||
                    IsLinkLocal(
                        address))
                {
                    continue;
                }


                var score =
                    0;

                if (hasGateway)
                {
                    score += 100;
                }

                if (networkInterface
                        .NetworkInterfaceType is
                    NetworkInterfaceType.Ethernet
                    or NetworkInterfaceType
                        .Wireless80211)
                {
                    score += 40;
                }

                if (IsPrivateIpv4(
                        address))
                {
                    score += 20;
                }


                candidates.Add(
                    (address, score));
            }
        }


        return candidates
            .OrderByDescending(
                candidate =>
                    candidate.Score)
            .Select(
                candidate =>
                    candidate.Address)
            .FirstOrDefault();
    }


    private static bool IsPrivateIpv4(
        IPAddress address)
    {
        var bytes =
            address.GetAddressBytes();

        return
            bytes[0] == 10 ||

            (bytes[0] == 172 &&
             bytes[1] >= 16 &&
             bytes[1] <= 31) ||

            (bytes[0] == 192 &&
             bytes[1] == 168);
    }


    private static bool IsLinkLocal(
        IPAddress address)
    {
        var bytes =
            address.GetAddressBytes();

        return
            bytes[0] == 169 &&
            bytes[1] == 254;
    }


    private static bool IsDefaultPort(
        string scheme,
        int port)
    {
        return
            string.Equals(
                scheme,
                "http",
                StringComparison.OrdinalIgnoreCase) &&
            port == 80 ||

            string.Equals(
                scheme,
                "https",
                StringComparison.OrdinalIgnoreCase) &&
            port == 443;
    }
}
