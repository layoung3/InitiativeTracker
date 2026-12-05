using InitiativeTracker.Core.Enums;
using InitiativeTracker.Core.Models;
using InitiativeTracker.Web.Hubs;
using InitiativeTracker.Web.Models;
using InitiativeTracker.Web.Rules.Dnd5e;
using InitiativeTracker.Web.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;
using Microsoft.AspNetCore.SignalR;

namespace InitiativeTracker.Web.Pages.Dm;

[Authorize(Roles = "DM")]
public class IndexModel : PageModel
{
    private readonly EncounterStateService _encounterState;
    private readonly IHubContext<EncounterHub> _encounterHub;
    private readonly PlayerRegistryService _playerRegistry;
    private readonly CharacterService _characterService;
    private readonly GameSessionService _gameSession;

    public IndexModel(EncounterStateService encounterState, IHubContext<EncounterHub> encounterHub,
        PlayerRegistryService playerRegistry, CharacterService characterService, GameSessionService gameSession)
    {
        _encounterState = encounterState;
        _encounterHub = encounterHub;
        _playerRegistry = playerRegistry;
        _characterService = characterService;
        _gameSession = gameSession;
    }

    public IReadOnlyList<ConnectedPlayerCharacter> ConnectedPlayerCharacters { get; private set; } = [];

    public IReadOnlyList<ConnectedPlayerOption> ConnectedPlayers { get; private set; } = [];

    private Encounter? _dmVisibleEncounter;
    public Encounter Encounter => _dmVisibleEncounter ??= _encounterState.GetDmVisibleEncounter();

    private IReadOnlySet<Guid>? _privateHpIds;
    private IReadOnlySet<Guid> PrivateHpIds => _privateHpIds ??=
        _characterService.GetPrivateHpCharacterIds(_encounterState.CurrentEncounter.Combatants
            .Where(c => c.PlayerCharacterId.HasValue)
            .Select(c => c.PlayerCharacterId!.Value));

    public bool IsPlayerHpPrivate(Combatant combatant) =>
        combatant.PlayerCharacterId is Guid id && PrivateHpIds.Contains(id);

    public string CurrentDisplayTheme => _encounterState.CurrentDisplayTheme;

    [BindProperty]
    public string CombatantName { get; set; } = string.Empty;

    [BindProperty]
    public int Initiative { get; set; }

    [BindProperty]
    public int? CurrentHp { get; set; }

    [BindProperty]
    public int? MaxHp { get; set; }

    [BindProperty]
    public int Quantity { get; set; } = 1;

    [BindProperty]
    public bool InitiallyHidden { get; set; }

    [BindProperty]
    public bool InitiallyHpHidden { get; set; }

    public bool CanUndo => _encounterState.CanUndo;

    public Combatant? ConditionCombatant { get; private set; }


    public IReadOnlyList<string> StandardConditions =>
            Dnd5eConditionCatalog.StandardConditions;

    public void OnGet(Guid? conditions = null)
    {
        LoadConnectedPlayers();
        LoadConnectedPlayerCharacters();

        if (conditions.HasValue)
        {
            ConditionCombatant = Encounter
                    .Combatants.SingleOrDefault(
                        x => x.Id == conditions.Value);
        }
    }

    public async Task<IActionResult> OnPostAddPlayerCharacterAsync(
        Guid characterId)
    {
        try
        {
            _encounterState
                .AddPlayerCharacter(
                    characterId, InitiallyHidden, InitiallyHpHidden);

            await BroadcastEncounterAsync();

            return RedirectToPage();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            LoadConnectedPlayerCharacters();

            return Page();
        }
    }

    public async Task<IActionResult> OnPostAddCombatant()
    {
        if (string.IsNullOrWhiteSpace(
            CombatantName))
        {
            ModelState.AddModelError(
                nameof(CombatantName),
                "Name is required.");

            return Page();
        }

        if (Quantity < 1 ||
            Quantity > 50)
        {
            ModelState.AddModelError(
                nameof(Quantity),
                "Quantity must be between 1 and 50.");

            return Page();
        }

        try
        {
            _encounterState.AddCombatants(
                CombatantName,
                Initiative,
                CurrentHp,
                MaxHp,
                Quantity, InitiallyHidden, InitiallyHpHidden);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostUpdateCombatant(
        Guid id,
        string name,
        int initiative,
        int? currentHp,
        int? maxHp)
    {
        try
        {
            // Keep initiative/name management working for the DM. For an
            // HP-private player, ignore submitted HP fields completely.
            if (_encounterState.IsPlayerHpPrivateCombatant(id))
                _encounterState.UpdateCombatantNameAndInitiative(id, name, initiative);
            else
                _encounterState.UpdateCombatant(id, name, initiative, currentHp, maxHp);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostDeleteCombatant(
        Guid id)
    {
        try
        {
            _encounterState.DeleteCombatant(id);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostStartCombat()
    {
        try
        {
            _encounterState.StartCombat();
            await BroadcastEncounterAsync();
        }
        catch (InvalidOperationException ex)
        {
            ModelState.AddModelError(string.Empty, ex.Message);
            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostNextTurn()
    {
        try
        {
            _encounterState.AdvanceTurn();
            await BroadcastEncounterAsync();
        }
        catch (InvalidOperationException ex)
        {
            ModelState.AddModelError(string.Empty, ex.Message);
            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostReset()
    {
        _encounterState.ResetEncounter();

        await BroadcastEncounterAsync();

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostAdjustHp(Guid id, int amount)
    {
        if (_encounterState.IsPlayerHpPrivateCombatant(id)) return StatusCode(403);
        try
        {
            _encounterState.AdjustHp(
                id,
                amount);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostSetHp(
    Guid id,
    int? currentHp)
    {
        if (_encounterState.IsPlayerHpPrivateCombatant(id)) return StatusCode(403);
        if (!currentHp.HasValue)
        {
            ModelState.AddModelError(
                string.Empty,
                "Current HP is required.");

            LoadConnectedPlayers();
            LoadConnectedPlayerCharacters();

            return Page();
        }

        try
        {
            _encounterState.SetCurrentHp(
                id,
                currentHp.Value);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            LoadConnectedPlayers();
            LoadConnectedPlayerCharacters();

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostSetTemporaryHpAsync(
    Guid id,
    int temporaryHp)
    {
        if (_encounterState.IsPlayerHpPrivateCombatant(id)) return StatusCode(403);
        try
        {
            _encounterState.SetTemporaryHp(
                id,
                temporaryHp);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            LoadConnectedPlayers();
            LoadConnectedPlayerCharacters();

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostDefeat(Guid id)
    {
        _encounterState.SetCombatantStatus(
            id,
            CombatantStatus.Defeated);

        await BroadcastEncounterAsync();

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostRemove(Guid id)
    {
        _encounterState.SetCombatantStatus(
            id,
            CombatantStatus.Removed);

        await BroadcastEncounterAsync();

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostRestore(Guid id)
    {
        _encounterState.SetCombatantStatus(
            id,
            CombatantStatus.Active);

        await BroadcastEncounterAsync();

        return RedirectToPage();
    }


    public async Task<IActionResult> OnPostSetDisplayThemeAsync(
        string theme)
    {
        try
        {
            var normalizedTheme =
                _encounterState.SetDisplayTheme(
                    theme);

            await _encounterHub.Clients.All.SendAsync(
                "DisplayThemeUpdated",
                normalizedTheme);

            return RedirectToPage();
        }
        catch (ArgumentException ex)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            LoadConnectedPlayers();
            LoadConnectedPlayerCharacters();

            return Page();
        }
    }


    private async Task BroadcastEncounterAsync()
    {
        var displayState =
            _encounterState.GetDisplayState();

        await _encounterHub.Clients.All.SendAsync(
            "EncounterUpdated",
            displayState);
    }

    public async Task<IActionResult> OnPostPreviousTurn()
    {
        try
        {
            _encounterState.PreviousTurn();

            await BroadcastEncounterAsync();
        }
        catch (InvalidOperationException ex)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostUndo()
    {
        if (_encounterState.Undo())
        {
            await BroadcastEncounterAsync();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostReorder(
        List<Guid> orderedIds)
    {
        try
        {
            _encounterState.ReorderCombatants(
                orderedIds);

            await BroadcastEncounterAsync();

            return new JsonResult(new
            {
                success = true
            });
        }
        catch (ArgumentException ex)
        {
            return BadRequest(new
            {
                success = false,
                message = ex.Message
            });
        }
    }

    public async Task<IActionResult> OnPostMoveCombatant(
        Guid id,
        int direction)
    {
        try
        {
            _encounterState.MoveCombatant(
                id,
                direction);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or ArgumentOutOfRangeException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            return Page();
        }

        return RedirectToPage();
    }

    public async Task<IActionResult> OnPostAssignControllerAsync(
        Guid combatantId,
        Guid? playerProfileId)
    {
        try
        {
            if (playerProfileId.HasValue)
            {
                var sessionId =
                    _gameSession
                        .CurrentSession
                        .SessionId;

                var isConnected =
                    _playerRegistry
                        .GetActivePlayers(
                            sessionId)
                        .Any(
                            x =>
                                x.PlayerProfileId ==
                                playerProfileId.Value);

                if (!isConnected)
                {
                    throw new InvalidOperationException(
                        "That player is no longer connected.");
                }
            }

            _encounterState
                .AssignCombatantController(
                    combatantId,
                    playerProfileId);

            await BroadcastEncounterAsync();

            return RedirectToPage();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            LoadConnectedPlayers();

            LoadConnectedPlayerCharacters();

            return Page();
        }
    }

    public async Task<IActionResult> OnPostSetVisibilityAsync(
        Guid combatantId,
        bool isHiddenFromPublic,
        bool isHpHiddenFromPublic)
    {
        try
        {
            _encounterState
                .SetCombatantVisibility(
                    combatantId,
                    isHiddenFromPublic,
                    isHpHiddenFromPublic);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            if (Request.Headers["X-Visibility-Autosave"] == "1")
                return new JsonResult(new { error = ex.Message }) { StatusCode = 400 };

            ModelState.AddModelError(
                string.Empty,
                ex.Message);

            LoadConnectedPlayers();
            LoadConnectedPlayerCharacters();

            return Page();
        }

        if (Request.Headers["X-Visibility-Autosave"] == "1")
            return new JsonResult(new { saved = true });
        return RedirectToPage();
    }

    private void LoadConnectedPlayerCharacters()
    {
        var sessionId =
            _gameSession
                .CurrentSession
                .SessionId;

        var activeConnections =
            _playerRegistry
                .GetActivePlayers(
                    sessionId);

        var connectedPlayers =
            activeConnections
                .GroupBy(
                    x => x.PlayerProfileId)
                .Select(
                    group => group
                        .OrderByDescending(
                            x => x.JoinedAtUtc)
                        .First())
                .ToList();

        var profileIds =
            connectedPlayers
                .Select(
                    x => x.PlayerProfileId)
                .ToList();

        var characters =
            _characterService
                .GetCharactersForProfiles(
                    profileIds);

        ConnectedPlayerCharacters =
            characters
                .Select(character =>
                {
                    var connection =
                        connectedPlayers
                            .Single(
                                x =>
                                    x.PlayerProfileId ==
                                    character.PlayerProfileId);

                    var alreadyAdded =
                        Encounter.Combatants.Any(
                            x =>
                                x.PlayerCharacterId ==
                                character.Id);

                    return new ConnectedPlayerCharacter
                    {
                        PlayerProfileId =
                            connection.PlayerProfileId,

                        PlayerName =
                            connection.Name,

                        CharacterId =
                            character.Id,

                        CharacterName =
                            character.Name,

                        Level =
                            character.Level,

                        CurrentHp =
                            character.HideHpFromDmAndDisplay ? 0 : character.CurrentHp,

                        MaxHp =
                            character.HideHpFromDmAndDisplay ? 0 : character.MaxHp,

                        IsHpPrivate = character.HideHpFromDmAndDisplay,

                        AlreadyAdded =
                            alreadyAdded
                    };
                })
                .OrderBy(x => x.PlayerName)
                .ThenBy(x => x.CharacterName)
                .ToList();
    }

    private void LoadConnectedPlayers()
    {
        var sessionId =
            _gameSession
                .CurrentSession
                .SessionId;

        var activeConnections =
            _playerRegistry
                .GetActivePlayers(
                    sessionId);

        ConnectedPlayers =
            activeConnections
                .GroupBy(
                    x => x.PlayerProfileId)
                .Select(
                    group =>
                    {
                        var latestConnection =
                            group
                                .OrderByDescending(
                                    x => x.JoinedAtUtc)
                                .First();

                        return new ConnectedPlayerOption
                        {
                            PlayerProfileId = latestConnection.PlayerProfileId,

                            PlayerName = latestConnection.Name
                        };
                    })
                .OrderBy(
                    x => x.PlayerName)
                .ToList();
    }

    public async Task<IActionResult> OnPostToggleCombatantConditionAsync(
        Guid combatantId,
        string conditionName)
    {
        if (!Dnd5eConditionCatalog
                .StandardConditions
                .Any(
                    x =>
                        string.Equals(
                            x,
                            conditionName,
                            StringComparison.OrdinalIgnoreCase)))
        {
            return BadRequest(
                "Unknown standard condition.");
        }


        var combatant =
            Encounter
                .Combatants
                .SingleOrDefault(
                    x =>
                        x.Id ==
                        combatantId);

        if (combatant is null)
        {
            return NotFound();
        }


        var existing =
            combatant
                .Conditions
                .FirstOrDefault(
                    x =>
                        string.Equals(
                            x.Name,
                            conditionName,
                            StringComparison.OrdinalIgnoreCase));


        if (existing is null)
        {
            _encounterState
                .AddCombatantCondition(
                    combatantId,
                    conditionName,
                    isCustom: false);
        }
        else
        {
            _encounterState
                .RemoveCombatantCondition(
                    combatantId,
                    existing.Id);
        }


        await BroadcastEncounterAsync();


        return RedirectToPage(
            new
            {
                conditions = combatantId
            });
    }

    public async Task<IActionResult> OnPostAddCustomCombatantConditionAsync(
        Guid combatantId,
        string customConditionName,
        string? customConditionNotes)
    {
        try
        {
            _encounterState
                .AddCombatantCondition(
                    combatantId,
                    customConditionName,
                    isCustom: true,
                    customConditionNotes);

            await BroadcastEncounterAsync();
        }
        catch (Exception ex)
            when (ex is ArgumentException
                  or InvalidOperationException)
        {
            TempData["ConditionError"] = ex.Message;
        }


        return RedirectToPage(
            new
            {
                conditions = combatantId
            });
    }

    public async Task<IActionResult> OnPostRemoveCombatantConditionAsync(
        Guid combatantId,
        Guid conditionId)
    {
        _encounterState
            .RemoveCombatantCondition(
                combatantId,
                conditionId);

        await BroadcastEncounterAsync();


        return RedirectToPage(
            new
            {
                conditions = combatantId
            });
    }
}