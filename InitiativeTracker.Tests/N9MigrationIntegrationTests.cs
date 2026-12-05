using InitiativeTracker.Web.Data;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using Microsoft.Extensions.DependencyInjection;

namespace InitiativeTracker.Tests;

public sealed class N9MigrationIntegrationTests
{
    private const string Previous = "20261006230924_AddHubIdentity";
    private const string Presentation = "20261031050702_AddPresentationAssets";
    private const string Privacy = "20261205033000_AddPlayerHpPrivacy";
    private static InitiativeTrackerDbContext Database(string directory) => new(
        new DbContextOptionsBuilder<InitiativeTrackerDbContext>().UseSqlite($"Data Source={Path.Combine(directory,"initiative-tracker.db")};Pooling=False").Options);
    private static WebApplicationFactory<EncounterStateService> Application(string directory) =>
        new TestApplicationFactory(directory, builder => builder
            .UseEnvironment("Production").UseSetting("Tracker:DataDirectory",directory));
    private static void CopyStoppedCheckpoint(string source,string destination)
    {
        Directory.CreateDirectory(destination);
        foreach(var path in Directory.GetFiles(source,"*",SearchOption.AllDirectories))
        {
            var target=Path.Combine(destination,Path.GetRelativePath(source,path));
            Directory.CreateDirectory(Path.GetDirectoryName(target)!); File.Copy(path,target);
        }
    }

    [Theory]
    [InlineData(Previous)]
    [InlineData(Presentation)]
    public async Task ActualFirstStartMigratesStoppedCheckpointAndCoherentRestoreDoesNotRunDown(string previousMigration)
    {
        var root=Path.Combine(Path.GetTempPath(),"n9-migration-"+Guid.NewGuid());
        var checkpoint=Path.Combine(root,"checkpoint"); var working=Path.Combine(root,"working"); var restored=Path.Combine(root,"restored");
        Directory.CreateDirectory(checkpoint);
        var hub=Guid.NewGuid(); var session=Guid.NewGuid(); var profile=Guid.NewGuid(); var character=Guid.NewGuid(); var display=Guid.NewGuid();
        var image=N9MediaTests.Raster(); var blob=Guid.NewGuid();
        try
        {
            using(var db=Database(checkpoint))
            {
                db.GetService<IMigrator>().Migrate(previousMigration);
                Assert.Equal(previousMigration,db.Database.GetAppliedMigrations().Last());
                db.AddRange(new ApplicationSettingsRecord{Id=1,HubId=hub,HubHostName="initiative-fixture"},
                    new GameSessionRecord{Id=1,SessionId=session,JoinCode="FIXTURE",DmPin="123456",PlayerJoinToken="fixture-player",DisplayToken="fixture-display",CreatedAtUtc=DateTime.UtcNow},
                    new PlayerProfile{Id=profile,Name="Checkpoint owner"},
                    new RegisteredDevice{Id=display,Name="Checkpoint display",IsTrusted=true,PairedAtUtc=DateTime.UtcNow});
                db.SaveChanges();
                // Seed using the *historical* schema, not today's EF entity:
                // the new optional HP privacy column must not exist in 0.1.5.
                db.Database.ExecuteSqlInterpolated($@"INSERT INTO PlayerCharacter
                    (Id,PlayerProfileId,Name,Level,ProficiencyBonus,MovementSpeed,CurrentHp,MaxHp,TemporaryHp,ArmorClass,
                     Inspiration,ExhaustionLevel,Strength,Dexterity,Constitution,Intelligence,Wisdom,Charisma,
                     StrengthSaveProficient,DexteritySaveProficient,ConstitutionSaveProficient,
                     IntelligenceSaveProficient,WisdomSaveProficient,CharismaSaveProficient,
                     IsActive,CreatedAtUtc,UpdatedAtUtc)
                     VALUES ({character},{profile},{"Checkpoint hero"},1,2,30,13,20,0,10,
                             0,0,10,10,10,10,10,10,
                             0,0,0,0,0,0,1,{DateTime.UtcNow},{DateTime.UtcNow})");
                if(previousMigration == Presentation)
                {
                    db.Add(new PresentationSettings{Id=1,ApplicationName="Migrated campaign",ShowApplicationLogo=true});
                    db.Add(new PresentationAsset{Scope="character",SubjectId=character,Kind="portrait",OwnerProfileId=profile,BlobId=blob,Length=image.Length,Width=80,Height=40}); db.SaveChanges();
                    var mediaDirectory=Path.Combine(checkpoint,"Media");
                    if(OperatingSystem.IsWindows()) Directory.CreateDirectory(mediaDirectory);
                    else Directory.CreateDirectory(mediaDirectory, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
                    File.WriteAllBytes(Path.Combine(checkpoint,"Media",blob.ToString("N")+".png"),image);
                }
            }
            var keys=Path.Combine(checkpoint,"DataProtection-Keys"); Directory.CreateDirectory(keys);
            var protectedCheckpoint=DataProtectionProvider.Create(new DirectoryInfo(keys),options=>options.SetApplicationName("InitiativeTracker"))
                .CreateProtector("n9-checkpoint").Protect("same checkpoint keys");
            CopyStoppedCheckpoint(checkpoint,working);
            using(var app=Application(working))
            {
                using var client=app.CreateClient(); Assert.True((await client.GetAsync("/system/health")).IsSuccessStatusCode);
                using var db=app.Services.GetRequiredService<IDbContextFactory<InitiativeTrackerDbContext>>().CreateDbContext();
                Assert.Equal(Privacy,db.Database.GetAppliedMigrations().Last()); Assert.Empty(db.Database.GetPendingMigrations());
                Assert.Equal(hub,db.ApplicationSettings.Single().HubId); Assert.Equal(session,db.GameSessions.Single().SessionId);
                var upgraded = db.PlayerCharacters.Single(x => x.Id == character);
                Assert.Equal(13, upgraded.CurrentHp);
                Assert.False(upgraded.HideHpFromDmAndDisplay);
                Assert.True(db.RegisteredDevices.Single(x=>x.Id==display).IsTrusted);
                if(previousMigration == Presentation)
                {
                    Assert.Equal("Migrated campaign",db.PresentationSettings.Single().ApplicationName);
                    Assert.Equal(image,app.Services.GetRequiredService<MediaStore>().Read("character",character,"portrait"));
                }
                else
                {
                    db.Add(new PresentationSettings{Id=1,ApplicationName="Migrated campaign",ShowApplicationLogo=true});
                    db.Add(new PresentationAsset{Scope="character",SubjectId=character,Kind="portrait",OwnerProfileId=profile,BlobId=blob,Length=image.Length,Width=80,Height=40}); db.SaveChanges();
                    File.WriteAllBytes(Path.Combine(working,"Media",blob.ToString("N")+".png"),image);
                }
                upgraded.HideHpFromDmAndDisplay = true;
                db.SaveChanges();
            }
            using(var app=Application(working))
            {
                using var client=app.CreateClient(); Assert.True((await client.GetAsync("/system/health")).IsSuccessStatusCode);
                using var db=app.Services.GetRequiredService<IDbContextFactory<InitiativeTrackerDbContext>>().CreateDbContext();
                Assert.Empty(db.Database.GetPendingMigrations()); Assert.Equal("Migrated campaign",db.PresentationSettings.Single().ApplicationName);
                Assert.True(db.PlayerCharacters.Single(x=>x.Id==character).HideHpFromDmAndDisplay);
                Assert.Equal(13,db.PlayerCharacters.Single(x=>x.Id==character).CurrentHp);
                Assert.Equal(image,app.Services.GetRequiredService<MediaStore>().Read("character",character,"portrait"));
                Assert.Equal("same checkpoint keys",DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(working,"DataProtection-Keys")),options=>options.SetApplicationName("InitiativeTracker"))
                    .CreateProtector("n9-checkpoint").Unprotect(protectedCheckpoint));
            }
            // Stopped full-checkpoint restoration to empty disposable storage, never Down
            // and never an old binary against the newer schema. Secure-state fencing
            // is independently exercised through the actual reviewed updater helper.
            CopyStoppedCheckpoint(checkpoint,restored);
            using(var db=Database(restored))
            {
                Assert.Equal(previousMigration,db.Database.GetAppliedMigrations().Last());
                Assert.Equal(hub,db.ApplicationSettings.Single().HubId); Assert.Equal(session,db.GameSessions.Single().SessionId);
                // Read from the historical row without assuming EF's exact
                // SQLite TEXT GUID normalization (upper/lower case).
                var restoredProfile = db.Database.SqlQueryRaw<string>(
                    "SELECT PlayerProfileId AS Value FROM PlayerCharacter").Single();
                Assert.True(string.Equals(profile.ToString("D"), restoredProfile,
                    StringComparison.OrdinalIgnoreCase));
                Assert.True(db.RegisteredDevices.Single(x=>x.Id==display).IsTrusted);
                using var command=db.Database.GetDbConnection().CreateCommand(); db.Database.OpenConnection();
                command.CommandText="SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('PresentationAssets','PresentationSettings')";
                Assert.Equal(previousMigration == Presentation ? 2L : 0L,command.ExecuteScalar());
                command.CommandText="SELECT count(*) FROM pragma_table_info('PlayerCharacter') WHERE name='HideHpFromDmAndDisplay'";
                Assert.Equal(0L,command.ExecuteScalar());
                command.CommandText="SELECT CurrentHp FROM PlayerCharacter";
                Assert.Equal(13L,command.ExecuteScalar());
                if(previousMigration == Presentation)
                {
                    Assert.Equal("Migrated campaign",db.PresentationSettings.Single().ApplicationName);
                    Assert.Equal(image,File.ReadAllBytes(Path.Combine(restored,"Media",blob.ToString("N")+".png")));
                }
            }
            Assert.Equal("same checkpoint keys",DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(restored,"DataProtection-Keys")),options=>options.SetApplicationName("InitiativeTracker"))
                .CreateProtector("n9-checkpoint").Unprotect(protectedCheckpoint));
        }
        finally {if(Directory.Exists(root))Directory.Delete(root,true);}
    }
}
