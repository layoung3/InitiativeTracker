using System.Net;
using System.Net.Security;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Connections.Features;
using Microsoft.AspNetCore.Connections;
using Microsoft.AspNetCore.Server.Kestrel.Https;

namespace InitiativeTracker.Web.Infrastructure;

public sealed record BrowserTlsSettings(bool Enabled, string Host, int Port, string Store, int PublicPort = 5445, string Ingress = "direct")
{
    public bool KernelRedirect => Ingress == "kernel443";
    public static bool ValidHostname(string? host) => host is { Length: <= 253 } && host == host.ToLowerInvariant() &&
        host.Split('.') is { Length: >= 3 } labels && labels.All(label => Regex.IsMatch(label, @"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")) &&
        !labels[^1].All(char.IsDigit) && !new[] { "local", "localhost", "test", "invalid", "example", "internal", "lan", "home", "arpa", "onion" }.Contains(labels[^1]);

    public static BrowserTlsSettings Read(IConfiguration configuration, string contentRoot)
    {
        var enabled = configuration.GetValue<bool>("BrowserTls:Enabled");
        var host = configuration["BrowserTls:Host"] ?? "";
        var port = configuration.GetValue<int?>("BrowserTls:Port") ?? 5445;
        var store = configuration["BrowserTls:Store"] ?? "";
        var ingress = configuration["BrowserTls:Ingress"] ?? "direct";
        var publicPort = configuration.GetValue<int?>("BrowserTls:PublicPort") ?? (ingress == "kernel443" ? 443 : 5445);
        if (enabled && (!OperatingSystem.IsLinux() || !ValidHostname(host) || port != 5445 ||
            ingress is not ("direct" or "kernel443") || publicPort != (ingress == "kernel443" ? 443 : 5445) ||
            !Path.IsPathFullyQualified(store) || Path.GetFullPath(store).StartsWith(Path.GetFullPath(contentRoot) + Path.DirectorySeparatorChar, StringComparison.Ordinal) ||
            Path.GetFullPath(store) == Path.GetFullPath(contentRoot) || store == "/" || configuration.GetValue<bool>("Tracker:UseHttpsRedirection")))
            throw new InvalidOperationException("Browser TLS requires Linux, a public FQDN, port 5445, a separate persistent store and redirection disabled.");
        return new(enabled, host, port, store, publicPort, ingress);
    }
}

/// <summary>Public browser trust only. Never used as an agent enrollment pin or DNS credential store.</summary>
public sealed class BrowserCertificateStore(BrowserTlsSettings settings, ILogger<BrowserCertificateStore> logger) : IDisposable, ITrustedBrowserOrigin
{
    private readonly object gate = new();
    private readonly List<CertificateGeneration> generations = [];
    private CertificateGeneration? current;
    private bool reportedReloadFailure;
    public DateTime? ExpiresAtUtc { get { lock (gate) return current?.Certificate.NotAfter.ToUniversalTime(); } }
    public string? Generation { get { lock (gate) return current?.Id; } }
    public bool Ready { get { lock (gate) return current is not null && Validate(current.Certificate, current.Chain, settings.Host); } }
    public BrowserTlsSettings Settings => settings;
    public bool Enabled => settings.Enabled;
    public string Origin => new UriBuilder("https", settings.Host, settings.PublicPort).Uri.GetLeftPart(UriPartial.Authority);
    public bool Physical(HttpContext context) => TrustedRequest(context) && context.Connection.RemoteIpAddress is { } remote && IPAddress.IsLoopback(remote) &&
        context.Connection.LocalIpAddress is { } local && IPAddress.IsLoopback(local) &&
        (!settings.KernelRedirect || context.Features.Get<BrowserIngress>() is { Physical: true });

    public static bool Validate(X509Certificate2 certificate, X509Certificate2Collection intermediates, string host,
        X509Certificate2? testRoot = null, DateTime? testTime = null)
    {
        if (!BrowserTlsSettings.ValidHostname(host) || !certificate.HasPrivateKey ||
            !certificate.MatchesHostname(host, allowWildcards: false, allowCommonName: false)) return false;
        var eku = certificate.Extensions.OfType<X509EnhancedKeyUsageExtension>().SingleOrDefault();
        if (eku is null || !eku.EnhancedKeyUsages.Cast<Oid>().Any(oid => oid.Value == "1.3.6.1.5.5.7.3.1")) return false;
        if (certificate.Extensions.OfType<X509BasicConstraintsExtension>().Any(c => c.CertificateAuthority)) return false;
        var san = certificate.Extensions.OfType<X509SubjectAlternativeNameExtension>().SingleOrDefault();
        if (san is null || !san.EnumerateDnsNames().SequenceEqual([host]) || san.EnumerateIPAddresses().Any()) return false;
        using var chain = new X509Chain();
        chain.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck;
        chain.ChainPolicy.DisableCertificateDownloads = true;
        chain.ChainPolicy.ExtraStore.AddRange(intermediates);
        chain.ChainPolicy.ApplicationPolicy.Add(new Oid("1.3.6.1.5.5.7.3.1"));
        if (testTime.HasValue) chain.ChainPolicy.VerificationTime = testTime.Value;
        // Unit-test injection only. Production loading has no custom-root configuration.
        if (testRoot is not null)
        {
            chain.ChainPolicy.TrustMode = X509ChainTrustMode.CustomRootTrust;
            chain.ChainPolicy.CustomTrustStore.Add(testRoot);
        }
        return chain.Build(certificate);
    }

    public void Reload()
    {
        if (!settings.Enabled) return;
        lock (gate)
        {
            try
            {
                CheckPath(settings.Store, true);
                var manifest = Path.Combine(settings.Store, "active.json");
                CheckPath(manifest, false);
                if (new FileInfo(manifest).Length > 256) throw new InvalidOperationException();
                using var document = JsonDocument.Parse(File.ReadAllText(manifest));
                if (document.RootElement.TryGetProperty("disabled", out var disabled) && disabled.ValueKind == JsonValueKind.True)
                { current = null; reportedReloadFailure = false; return; }
                var id = document.RootElement.GetProperty("generation").GetString() ?? "";
                if (!Regex.IsMatch(id, "^[a-f0-9]{32}$")) throw new InvalidOperationException();
                if (current?.Id == id) { reportedReloadFailure = false; return; }
                // SslStream owns its selected context by a strong reference during TLS use.
                // Bound our cache, then let retired contexts/certificates finalize only after
                // all stream references disappear. Never Dispose a context still in use.
                var cached = generations.FirstOrDefault(x => x.Id == id);
                if (cached is not null && Validate(cached.Certificate, cached.Chain, settings.Host)) { current = cached; reportedReloadFailure = false; return; }
                var folder = Path.Combine(settings.Store, id);
                CheckPath(folder, true);
                var bundle = Path.Combine(folder, "bundle.pfx");
                CheckPath(bundle, false);
                if (new FileInfo(bundle).Length > 262144) throw new InvalidOperationException();
                var collection = X509CertificateLoader.LoadPkcs12CollectionFromFile(bundle, "", X509KeyStorageFlags.EphemeralKeySet);
                var adopted = false;
                try
                {
                    var keys = collection.Cast<X509Certificate2>().Where(c => c.HasPrivateKey).ToArray();
                    if (keys.Length != 1) throw new InvalidOperationException();
                    var certificate = keys[0];
                    var chain = new X509Certificate2Collection(collection.Cast<X509Certificate2>().Where(c => !ReferenceEquals(c, certificate)).ToArray());
                    if (!Validate(certificate, chain, settings.Host)) throw new InvalidOperationException();
                    var next = new CertificateGeneration(id, certificate, chain, SslStreamCertificateContext.Create(certificate, chain, offline: true));
                    generations.Add(next);
                    if (generations.Count > 4) generations.RemoveAt(0);
                    current = next;
                    adopted = true;
                    reportedReloadFailure = false;
                }
                finally { if (!adopted) foreach (var certificate in collection) certificate.Dispose(); }

            }
            catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or CryptographicException or InvalidOperationException or JsonException or KeyNotFoundException)
            {
                // Do not log exception text, paths, keys, provider output or certificate contents.
                if (!reportedReloadFailure) logger.LogWarning("Browser certificate reload rejected ({FailureKind}); retaining any valid previous generation.",
                    exception is UnauthorizedAccessException ? "permission" : exception is IOException ? "file" : exception is CryptographicException ? "certificate" : "validation");
                reportedReloadFailure = true;
            }
        }
    }

    public SslServerAuthenticationOptions Handshake(string? serverName)
    {
        lock (gate)
        {
            if (!string.Equals(serverName, settings.Host, StringComparison.OrdinalIgnoreCase) || current is null || !Validate(current.Certificate, current.Chain, settings.Host))
                throw new AuthenticationException("Trusted browser HTTPS is unavailable.");
            return new SslServerAuthenticationOptions
            {
                ServerCertificateContext = current.Context,
                EnabledSslProtocols = SslProtocols.Tls12 | SslProtocols.Tls13,
                ApplicationProtocols = [SslApplicationProtocol.Http2, SslApplicationProtocol.Http11],
                ClientCertificateRequired = false,
                AllowRenegotiation = false
            };
        }
    }

    private bool TlsAuthority(HttpContext context) => settings.Enabled && context.Request.IsHttps &&
        context.Features.Get<ITlsHandshakeFeature>() is not null && context.Connection.LocalPort == settings.Port &&
        (context.Request.Host.Port ?? 443) == settings.PublicPort && string.Equals(context.Request.Host.Host, settings.Host, StringComparison.OrdinalIgnoreCase);
    internal bool MatchesCanonicalTransport(HttpContext context) => TlsAuthority(context) &&
        (!settings.KernelRedirect || context.Features.Get<BrowserIngress>() is { Canonical: true } ingress && ingress.Matches(context));
    public bool TrustedRequest(HttpContext context) => MatchesCanonicalTransport(context) && Ready;
    internal bool MatchesStatusProbeTransport(HttpContext context) => settings.KernelRedirect && TlsAuthority(context) &&
        !context.Request.PathBase.HasValue && string.Equals(context.Request.Path.Value, "/system/https-status", StringComparison.Ordinal) && !context.Request.QueryString.HasValue &&
        (HttpMethods.IsGet(context.Request.Method) || HttpMethods.IsHead(context.Request.Method)) &&
        context.Features.Get<BrowserIngress>() is { LocalProbe: true } ingress && ingress.Matches(context);
    public bool StatusProbe(HttpContext context) => MatchesStatusProbeTransport(context) && Ready;

    public static void CheckPath(string path, bool directory)
    {
        if (!Path.IsPathFullyQualified(path)) throw new InvalidOperationException("Absolute path required.");
        FileSystemInfo item = directory ? new DirectoryInfo(path) : new FileInfo(path);
        for (FileSystemInfo? parent = item; parent is not null; parent = parent is DirectoryInfo d ? d.Parent : ((FileInfo)parent).Directory)
        {
            if (!parent.Exists || parent.LinkTarget is not null) throw new InvalidOperationException("Unsafe certificate path.");
            if (OperatingSystem.IsLinux())
            {
                var mode = File.GetUnixFileMode(parent.FullName);
                var writable = mode & (UnixFileMode.GroupWrite | UnixFileMode.OtherWrite);
                if (writable != 0 && !(parent is DirectoryInfo && (parent.FullName is "/tmp" or "/var/tmp") && mode.HasFlag(UnixFileMode.StickyBit))) throw new InvalidOperationException("Writable certificate path.");
            }
        }
        if (OperatingSystem.IsLinux())
        {
            var mode = File.GetUnixFileMode(path);
            if ((mode & (UnixFileMode.OtherRead | UnixFileMode.OtherExecute | UnixFileMode.OtherWrite | UnixFileMode.GroupWrite)) != 0)
                throw new InvalidOperationException("Certificate permissions are too broad.");
        }
    }

    public void Dispose() { foreach (var item in generations) { item.Certificate.Dispose(); foreach (var certificate in item.Chain) certificate.Dispose(); } }
    private sealed record CertificateGeneration(string Id, X509Certificate2 Certificate, X509Certificate2Collection Chain, SslStreamCertificateContext Context);
}

public sealed class BrowserCertificateReloader(BrowserCertificateStore store) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(2));
        do { store.Reload(); } while (await timer.WaitForNextTickAsync(stoppingToken));
    }
}

public static class BrowserTls
{
    public static void Configure(WebApplicationBuilder builder)
    {
        var settings = BrowserTlsSettings.Read(builder.Configuration, builder.Environment.ContentRootPath);
        builder.Services.AddSingleton(settings);
        builder.Services.AddSingleton<BrowserCertificateStore>();
        builder.Services.AddSingleton<ITrustedBrowserOrigin>(sp => sp.GetRequiredService<BrowserCertificateStore>());
        if (!settings.Enabled) return;
        builder.Services.AddHostedService<BrowserCertificateReloader>();
        builder.WebHost.ConfigureKestrel((context, options) =>
        {
            // Preserve configured HTTP endpoints; keep the normal fallback when no endpoints exist.
            if (!context.Configuration.GetSection("Kestrel:Endpoints").GetChildren().Any())
                options.ListenAnyIP(context.Configuration.GetValue<int?>("Tracker:LanPort") ?? 5000);
            options.ListenAnyIP(settings.Port, listen =>
            {
                if (settings.KernelRedirect) listen.Use(next => connection =>
                {
                    var ingress = BrowserIngress.Capture(connection.Features.Get<IConnectionSocketFeature>()?.Socket);
                    if (ingress is not null) connection.Features.Set(ingress);
                    return next(connection);
                });
                listen.UseHttps(new TlsHandshakeCallbackOptions
                {
                    OnConnection = connection => new ValueTask<SslServerAuthenticationOptions>(
                        options.ApplicationServices.GetRequiredService<BrowserCertificateStore>().Handshake(connection.ClientHelloInfo.ServerName))
                });
            });
        });
    }

    public static bool Sensitive(HttpRequest request)
    {
        var path = request.Path;
        if (path.StartsWithSegments("/media")) return true;
        if (HttpMethods.IsGet(request.Method) || HttpMethods.IsHead(request.Method) || HttpMethods.IsOptions(request.Method)) return false;
        if (path.StartsWithSegments("/appearance")) return true;
        var handler = request.Query["handler"].ToString().ToUpperInvariant();
        return (path.StartsWithSegments("/player/character") || path.StartsWithSegments("/player/editcharacter")) &&
            handler is "UPLOADPORTRAIT" or "REMOVEPORTRAIT" or "UPLOADBANNER" or "REMOVEBANNER" ||
            path.StartsWithSegments("/dm/network") && handler is "PROVISION" or "VALIDATE" or "ROTATEHOTSPOTPASSWORD" or "UNLOCKNETWORK";
    }

    /// <summary>
    /// A legacy browser navigation or form submission must not turn into a
    /// downloaded empty response. Refuse the original request before its
    /// handler executes and offer fresh, fixed HTTPS entry points. Do not
    /// replay POST bodies, cookies, invite tokens or request-supplied URLs.
    /// </summary>
    public static async Task RequireTrustedBrowserAsync(HttpContext context, ITrustedBrowserOrigin origin)
    {
        context.Response.StatusCode = StatusCodes.Status426UpgradeRequired;
        context.Response.Headers.CacheControl = "no-store";
        context.Response.Headers.Pragma = "no-cache";
        context.Response.Headers["Referrer-Policy"] = "no-referrer";
        context.Response.Headers["X-Content-Type-Options"] = "nosniff";
        context.Response.Headers["X-Frame-Options"] = "DENY";
        context.Response.Headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
        // Keep private media failures as non-image failures, not an HTML
        // document posing as a portrait. HEAD must not send a body.
        if (context.Request.Path.StartsWithSegments("/media"))
        {
            context.Response.ContentType = "text/plain; charset=utf-8";
            if (!HttpMethods.IsHead(context.Request.Method))
                await context.Response.WriteAsync("Trusted HTTPS is required.", context.RequestAborted);
            return;
        }
        context.Response.ContentType = "text/html; charset=utf-8";
        if (HttpMethods.IsHead(context.Request.Method)) return;
        var safeOrigin = WebUtility.HtmlEncode(origin.Origin.TrimEnd('/'));
        var html = $$"""
            <!doctype html>
            <html lang="en"><head><meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Secure connection required - InitiativeTracker</title>
            <style>body{font:1rem system-ui,sans-serif;max-width:38rem;margin:2rem auto;padding:1rem;line-height:1.5} a{display:block;padding:.65rem 0;overflow-wrap:anywhere}</style>
            </head><body><main>
            <h1>Secure connection required</h1>
            <p>This action was not performed. Open the trusted HTTPS hub, sign in, and try again.</p>
            <p>Join the same Wi-Fi as the hub. If you already have a player profile, use your existing profile or its recovery key rather than creating a duplicate.</p>
            <a href="{{safeOrigin}}/join">Open secure player join</a>
            <a href="{{safeOrigin}}/dm/login">Open secure DM login</a>
            <a href="{{safeOrigin}}/display/pair">Open secure display pairing</a>
            <p>If the secure address cannot be reached, check the hub's network status. Do not bypass certificate warnings.</p>
            </main></body></html>
            """;
        await context.Response.WriteAsync(html, context.RequestAborted);
    }

    public static async Task Guard(HttpContext context, RequestDelegate next)
    {
        var store = context.RequestServices.GetRequiredService<BrowserCertificateStore>();
        var origin = context.RequestServices.GetRequiredService<ITrustedBrowserOrigin>();
        if (context.Request.Path.StartsWithSegments("/secure-access") && !origin.Enabled) { context.Response.StatusCode = 404; return; }
        if (context.Request.Path.StartsWithSegments("/secure-access") && !origin.TrustedRequest(context)) { await RequireTrustedBrowserAsync(context, origin); return; }
        if (store.StatusProbe(context)) { await next(context); return; } // Status only; never general authority.
        if (store.Settings.Enabled && context.Connection.LocalPort == store.Settings.Port && !origin.TrustedRequest(context))
        { context.Response.StatusCode = 421; context.Response.Headers.CacheControl = "no-store"; return; }
        // The newly configured public hostname never serves an HTTP fallback, including login forms.
        // Existing .local/IP gameplay origins retain their current migration behavior.
        if (store.Settings.Enabled && (Sensitive(context.Request) ||
            string.Equals(context.Request.Host.Host, store.Settings.Host, StringComparison.OrdinalIgnoreCase)) && !origin.TrustedRequest(context))
        { await RequireTrustedBrowserAsync(context, origin); return; }
        // Canonical browser WebSocket handshakes carry Origin. Keep legacy HTTP
        // gameplay migration independent; do not accept a cross-site upgrade at 443.
        if (store.Settings.KernelRedirect && context.Request.Path.StartsWithSegments("/hubs/encounter") &&
            (HttpMethods.IsConnect(context.Request.Method) || context.Request.Headers.Upgrade.ToString().Split(',').Any(value => value.Trim().Equals("websocket", StringComparison.OrdinalIgnoreCase))) &&
            origin.TrustedRequest(context) &&
            context.Request.Headers.Origin.ToString() != origin.Origin)
        { context.Response.StatusCode = 403; context.Response.Headers.CacheControl = "no-store"; return; }
        await next(context);
    }
}
