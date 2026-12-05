using InitiativeTracker.Web.Data;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace InitiativeTracker.Web.Migrations;

// Existing character HP values remain unchanged; sharing is opt-out by default.
// This migration only adds a per-character visibility preference.
[DbContext(typeof(InitiativeTrackerDbContext))]
[Migration("20261205033000_AddPlayerHpPrivacy")]
public sealed class AddPlayerHpPrivacy : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<bool>(
            name: "HideHpFromDmAndDisplay",
            table: "PlayerCharacter",
            type: "INTEGER",
            nullable: false,
            defaultValue: false);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(
            name: "HideHpFromDmAndDisplay",
            table: "PlayerCharacter");
    }
}
