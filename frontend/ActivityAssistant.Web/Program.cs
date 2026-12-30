using ActivityAssistant.Web.Models;
using ActivityAssistant.Web.Services;
using Microsoft.AspNetCore.Server.Kestrel.Core;
using Microsoft.Extensions.Options;
using Yarp.ReverseProxy.Configuration;

var builder = WebApplication.CreateBuilder(args);

// Settings are read when the services are created, so every configuration source applies
// (appsettings.json, environment variables such as Backend__BaseUrl, the command line).
builder.Services.Configure<BackendOptions>(builder.Configuration.GetSection(BackendOptions.Section));
static BackendOptions Backend(IServiceProvider sp) => sp.GetRequiredService<IOptions<BackendOptions>>().Value;

// Activity files and meeting audio pass through this site to the backend.
builder.Services.AddOptions<KestrelServerOptions>().Configure<IOptions<BackendOptions>>(
    (k, backend) => k.Limits.MaxRequestBodySize = (long)backend.Value.MaxRequestBodyMegabytes * 1024 * 1024);

builder.Services.AddControllersWithViews();
builder.Services.AddHttpClient<AssistantBackendClient>((sp, c) =>
{
    c.BaseAddress = new Uri(Backend(sp).BaseUrl.TrimEnd('/') + "/");
    c.Timeout = TimeSpan.FromSeconds(10);
});
builder.Services.AddReverseProxy();
builder.Services.AddSingleton<IProxyConfigProvider>(sp =>
    new InMemoryConfigProvider(BackendProxy.Routes(), BackendProxy.Clusters(Backend(sp))));

var app = builder.Build();

if (!app.Environment.IsDevelopment())
{
    app.UseExceptionHandler("/ActivityView/Error");
}

app.UseStaticFiles();
app.UseRouting();

app.MapReverseProxy();
app.MapControllerRoute(name: "default", pattern: "{controller=ActivityView}/{action=Index}/{id?}");

app.Run();

/// <summary>Visible to the integration tests.</summary>
public partial class Program { }
