using InitiativeTracker.Core.Enums;

namespace InitiativeTracker.Core.Models;

public class Encounter
{
    public Guid Id { get; set; } = Guid.NewGuid();

    public string Name { get; set; } = string.Empty;

    public int Round { get; private set; }

    public bool IsStarted { get; private set; }

    public Guid? CurrentCombatantId { get; private set; }

    public List<Combatant> Combatants { get; private set; } = [];

    public Combatant? CurrentCombatant =>
        CurrentCombatantId.HasValue
            ? Combatants.FirstOrDefault(c => c.Id == CurrentCombatantId.Value)
            : null;

    public int ActiveCombatantCount =>
        Combatants.Count(c => c.IsActive);

    public void AddCombatant(Combatant combatant)
    {
        ArgumentNullException.ThrowIfNull(combatant);

        if (IsStarted)
        {
            throw new InvalidOperationException(
                "Combatants cannot be added through encounter setup after combat starts.");
        }

        if (string.IsNullOrWhiteSpace(combatant.Name))
        {
            throw new ArgumentException(
                "Combatant must have a name.",
                nameof(combatant));
        }

        if (combatant.MaxHp < 0)
        {
            throw new ArgumentException(
                "Maximum HP cannot be negative.",
                nameof(combatant));
        }

        if (combatant.CurrentHp < 0)
        {
            throw new ArgumentException(
                "Current HP cannot be negative.",
                nameof(combatant));
        }

        combatant.Name = combatant.Name.Trim();

        if (!combatant.CurrentHp.HasValue &&
            combatant.MaxHp.HasValue)
        {
            combatant.CurrentHp =
                combatant.MaxHp;
        }

        if (combatant.CurrentHp.HasValue)
        {
            combatant.CurrentHp = ClampHp(
                combatant.CurrentHp.Value,
                combatant.MaxHp);
        }

        combatant.SortOrder =
            Combatants.Count;

        Combatants.Add(combatant);
    }

    public void AssignCombatantController(
        Guid combatantId,
        Guid? playerProfileId)
    {
        var combatant =
            GetCombatant(combatantId);

        combatant.AssignedPlayerProfileId =
            playerProfileId;
    }

    public void ClearControllerAssignments(
        Guid playerProfileId)
    {
        foreach (var combatant in Combatants)
        {
            if (combatant.AssignedPlayerProfileId ==
                playerProfileId)
            {
                combatant.AssignedPlayerProfileId =
                    null;
            }
        }
    }

    public void StartCombat()
    {
        var activeCombatants = Combatants
            .Where(c => c.IsActive)
            .OrderByDescending(c => c.Initiative)
            .ThenBy(c => c.SortOrder)
            .ToList();

        if (activeCombatants.Count == 0)
        {
            throw new InvalidOperationException(
                "Cannot start combat without an active combatant.");
        }

        for (var i = 0; i < activeCombatants.Count; i++)
        {
            activeCombatants[i].SortOrder = i;
        }

        Round = 1;
        IsStarted = true;
        CurrentCombatantId = activeCombatants[0].Id;
    }

    public void AdvanceTurn()
    {
        if (!IsStarted)
        {
            throw new InvalidOperationException(
                "Combat has not been started.");
        }

        var activeCombatants = Combatants
            .Where(c => c.IsActive)
            .OrderBy(c => c.SortOrder)
            .ToList();

        if (activeCombatants.Count == 0)
        {
            throw new InvalidOperationException(
                "There are no active combatants remaining.");
        }

        var currentCombatant = CurrentCombatant;

        if (currentCombatant is null)
        {
            CurrentCombatantId = activeCombatants[0].Id;
            return;
        }

        var nextCombatant = activeCombatants
            .FirstOrDefault(c => c.SortOrder > currentCombatant.SortOrder);

        if (nextCombatant is not null)
        {
            CurrentCombatantId = nextCombatant.Id;
            return;
        }

        // If no active combatants remain after the current position, next round
        CurrentCombatantId = activeCombatants[0].Id;
        Round++;
    }

    public Combatant GetCombatant(Guid combatantId)
    {
        return Combatants.FirstOrDefault(c => c.Id == combatantId)
            ?? throw new ArgumentException(
                "Combatant was not found.",
                nameof(combatantId));
    }

    public void AdjustHp(Guid combatantId, int amount)
    {
        var combatant =
            GetCombatant(combatantId);

        if (!combatant.CurrentHp.HasValue)
        {
            return;
        }

        if (amount < 0)
        {
            var damage =
                Math.Abs(amount);

            if (combatant.TemporaryHp > 0)
            {
                var absorbed =
                    Math.Min(
                        combatant.TemporaryHp,
                        damage);

                combatant.TemporaryHp -=
                    absorbed;

                damage -=
                    absorbed;
            }

            if (damage > 0)
            {
                combatant.CurrentHp =
                    Math.Max(
                        0,
                        combatant.CurrentHp.Value -
                        damage);
            }
        }
        else
        {
            combatant.CurrentHp =
                combatant.MaxHp.HasValue
                    ? Math.Min(
                        combatant.MaxHp.Value,
                        combatant.CurrentHp.Value +
                        amount)
                    : combatant.CurrentHp.Value +
                      amount;
        }
    }

    public void SetCurrentHp(Guid combatantId, int? currentHp)
    {
        var combatant = GetCombatant(combatantId);

        if (!currentHp.HasValue)
        {
            combatant.CurrentHp = null;
            return;
        }

        combatant.CurrentHp = ClampHp(
            currentHp.Value,
            combatant.MaxHp);
    }

    public void SetTemporaryHp(
        Guid combatantId,
        int temporaryHp)
    {
        var combatant =
            GetCombatant(combatantId);

        combatant.TemporaryHp =
            Math.Max(0, temporaryHp);
    }

    public void SetCombatantStatus(
        Guid combatantId,
        CombatantStatus status)
    {
        var combatant = GetCombatant(combatantId);

        var wasCurrent =
            CurrentCombatantId == combatant.Id;

        combatant.Status = status;

        if (IsStarted &&
            wasCurrent &&
            !combatant.IsActive)
        {
            MoveToNextActiveCombatant(
                combatant.SortOrder);
        }
    }

    private static int ClampHp(
        int hp,
        int? maxHp)
    {
        hp = Math.Max(0, hp);

        if (maxHp.HasValue)
        {
            hp = Math.Min(hp, maxHp.Value);
        }

        return hp;
    }

    private void MoveToNextActiveCombatant(
        int previousSortOrder)
    {
        var activeCombatants = Combatants
            .Where(c => c.IsActive)
            .OrderBy(c => c.SortOrder)
            .ToList();

        if (activeCombatants.Count == 0)
        {
            CurrentCombatantId = null;
            return;
        }

        var nextCombatant = activeCombatants
            .FirstOrDefault(
                c => c.SortOrder > previousSortOrder);

        if (nextCombatant is not null)
        {
            CurrentCombatantId = nextCombatant.Id;
            return;
        }

        CurrentCombatantId =
            activeCombatants[0].Id;

        Round++;
    }

    public EncounterSnapshot CreateSnapshot()
    {
        return new EncounterSnapshot
        {
            Id = Id,
            Name = Name,
            Round = Round,
            IsStarted = IsStarted,
            CurrentCombatantId = CurrentCombatantId,

            Combatants = Combatants
                .Select(c => new CombatantSnapshot
                {
                    Id = c.Id,
                    Name = c.Name,
                    Initiative = c.Initiative,
                    SortOrder = c.SortOrder,
                    CurrentHp = c.CurrentHp,
                    MaxHp = c.MaxHp,
                    TemporaryHp = c.TemporaryHp,
                    ExhaustionLevel = c.ExhaustionLevel,
                    Status = c.Status,
                    PlayerCharacterId = c.PlayerCharacterId,
                    AssignedPlayerProfileId = c.AssignedPlayerProfileId,
                    IsHiddenFromPublic = c.IsHiddenFromPublic,
                    IsHpHiddenFromPublic = c.IsHpHiddenFromPublic,
                    Conditions = c.Conditions.Select(condition =>
                                new CombatantConditionSnapshot
                                {
                                    Id = condition.Id,
                                    Name = condition.Name,
                                    IsCustom = condition.IsCustom,
                                    Notes = condition.Notes
                                }).ToList()
                })
                .ToList()
        };
    }

    public static Encounter FromSnapshot(
        EncounterSnapshot snapshot)
    {
        ArgumentNullException.ThrowIfNull(snapshot);

        var encounter = new Encounter
        {
            Id = snapshot.Id,
            Name = snapshot.Name,
            Round = snapshot.Round,
            IsStarted = snapshot.IsStarted,
            CurrentCombatantId = snapshot.CurrentCombatantId
        };

        encounter.Combatants.AddRange(
            snapshot.Combatants.Select(c => new Combatant
            {
                Id = c.Id,
                Name = c.Name,
                Initiative = c.Initiative,
                SortOrder = c.SortOrder,
                CurrentHp = c.CurrentHp,
                MaxHp = c.MaxHp,
                TemporaryHp = c.TemporaryHp,
                    ExhaustionLevel = c.ExhaustionLevel ?? 0,
                Status = c.Status,
                PlayerCharacterId = c.PlayerCharacterId,
                AssignedPlayerProfileId = c.AssignedPlayerProfileId,
                IsHiddenFromPublic = c.IsHiddenFromPublic,
                IsHpHiddenFromPublic = c.IsHpHiddenFromPublic,
                Conditions = c.Conditions.Select(condition =>
                            new CombatantCondition
                            {
                                Id = condition.Id,
                                Name = condition.Name,
                                IsCustom = condition.IsCustom,
                                Notes = condition.Notes
                            }).ToList()
            }));

        return encounter;
    }

    public void PreviousTurn()
    {
        if (!IsStarted)
        {
            throw new InvalidOperationException(
                "Combat has not been started.");
        }

        var activeCombatants = Combatants
            .Where(c => c.IsActive)
            .OrderBy(c => c.SortOrder)
            .ToList();

        if (activeCombatants.Count == 0)
        {
            throw new InvalidOperationException(
                "There are no active combatants remaining.");
        }

        var currentCombatant = CurrentCombatant;

        if (currentCombatant is null)
        {
            CurrentCombatantId = activeCombatants[0].Id;
            return;
        }

        var currentIndex = activeCombatants.FindIndex(
            c => c.Id == currentCombatant.Id);

        if (currentIndex > 0)
        {
            CurrentCombatantId =
                activeCombatants[currentIndex - 1].Id;

            return;
        }

        // Don't allow going backward before Round 1.
        if (Round <= 1)
        {
            return;
        }

        Round--;

        CurrentCombatantId =
            activeCombatants[^1].Id;
    }

    public void ReorderCombatants(
        IReadOnlyList<Guid> orderedIds)
    {
        ArgumentNullException.ThrowIfNull(orderedIds);

        if (orderedIds.Count != Combatants.Count)
        {
            throw new ArgumentException(
                "The new order must include every combatant.",
                nameof(orderedIds));
        }

        if (orderedIds.Distinct().Count() != orderedIds.Count)
        {
            throw new ArgumentException(
                "The new order contains duplicate combatants.",
                nameof(orderedIds));
        }

        var combatantIds = Combatants
            .Select(c => c.Id)
            .ToHashSet();

        if (orderedIds.Any(id => !combatantIds.Contains(id)))
        {
            throw new ArgumentException(
                "The new order contains an unknown combatant.",
                nameof(orderedIds));
        }

        for (var i = 0; i < orderedIds.Count; i++)
        {
            var combatant = GetCombatant(
                orderedIds[i]);

            combatant.SortOrder = i;
        }
    }

    public void MoveCombatant(
        Guid combatantId,
        int direction)
    {
        if (direction != -1 &&
            direction != 1)
        {
            throw new ArgumentOutOfRangeException(
                nameof(direction),
                "Direction must be -1 or 1.");
        }

        var ordered = Combatants
            .OrderBy(c => c.SortOrder)
            .ToList();

        var currentIndex = ordered.FindIndex(
            c => c.Id == combatantId);

        if (currentIndex < 0)
        {
            throw new ArgumentException(
                "Combatant was not found.",
                nameof(combatantId));
        }

        var targetIndex =
            currentIndex + direction;

        if (targetIndex < 0 ||
            targetIndex >= ordered.Count)
        {
            return;
        }

        (ordered[currentIndex], ordered[targetIndex]) =
            (ordered[targetIndex], ordered[currentIndex]);

        for (var i = 0; i < ordered.Count; i++)
        {
            ordered[i].SortOrder = i;
        }
    }

    // An HP-private character can still be ordered and named by the DM,
    // without requiring or reading any hidden health values.
    public void UpdateCombatantNameAndInitiative(Guid combatantId, string name, int initiative)
    {
        if (IsStarted)
            throw new InvalidOperationException("Combatant setup cannot be edited after combat starts.");
        if (string.IsNullOrWhiteSpace(name))
            throw new ArgumentException("Combatant must have a name.", nameof(name));
        var combatant = GetCombatant(combatantId);
        combatant.Name = name.Trim();
        combatant.Initiative = initiative;
    }

    public void UpdateCombatant(
        Guid combatantId,
        string name,
        int initiative,
        int? currentHp,
        int? maxHp)
    {
        if (IsStarted)
        {
            throw new InvalidOperationException(
                "Combatant setup cannot be edited after combat starts.");
        }

        if (string.IsNullOrWhiteSpace(name))
        {
            throw new ArgumentException(
                "Combatant must have a name.",
                nameof(name));
        }

        if (currentHp < 0)
        {
            throw new ArgumentException(
                "Current HP cannot be negative.",
                nameof(currentHp));
        }

        if (maxHp < 0)
        {
            throw new ArgumentException(
                "Maximum HP cannot be negative.",
                nameof(maxHp));
        }

        var combatant =
            GetCombatant(combatantId);

        combatant.Name =
            name.Trim();

        combatant.Initiative =
            initiative;

        combatant.MaxHp =
            maxHp;

        if (!currentHp.HasValue &&
            maxHp.HasValue)
        {
            combatant.CurrentHp =
                maxHp;
        }
        else if (currentHp.HasValue)
        {
            combatant.CurrentHp =
                ClampHp(
                    currentHp.Value,
                    maxHp);
        }
        else
        {
            combatant.CurrentHp = null;
        }
    }

    public void DeleteCombatant(
        Guid combatantId)
    {
        if (IsStarted)
        {
            throw new InvalidOperationException(
                "Combatants cannot be deleted through encounter setup after combat starts.");
        }

        var combatant =
            GetCombatant(combatantId);

        Combatants.Remove(combatant);

        NormalizeSortOrder();
    }

    private void NormalizeSortOrder()
    {
        var ordered = Combatants
            .OrderBy(c => c.SortOrder)
            .ToList();

        for (var i = 0; i < ordered.Count; i++)
        {
            ordered[i].SortOrder = i;
        }
    }

    public void SetCombatantInitiative(
        Guid combatantId,
        int initiative)
    {
        if (IsStarted)
        {
            throw new InvalidOperationException(
                "Initiative cannot be changed after combat starts.");
        }

        var combatant =
            GetCombatant(combatantId);

        combatant.Initiative =
            initiative;
    }

    public void SetCombatantVisibility(
        Guid combatantId,
        bool isHiddenFromPublic,
        bool isHpHiddenFromPublic)
    {
        var combatant =
            GetCombatant(combatantId);

        combatant.IsHiddenFromPublic =
            isHiddenFromPublic;

        combatant.IsHpHiddenFromPublic =
            isHpHiddenFromPublic;
    }

    public void AddCombatantCondition(
        Guid combatantId,
        CombatantCondition condition)
    {
        ArgumentNullException.ThrowIfNull(
            condition);

        if (string.IsNullOrWhiteSpace(
                condition.Name))
        {
            throw new ArgumentException(
                "Condition name is required.",
                nameof(condition));
        }

        var combatant =
            GetCombatant(
                combatantId);

        var normalizedName =
            condition.Name.Trim();

        if (normalizedName.Length > 100)
        {
            throw new ArgumentException(
                "Condition name cannot exceed 100 characters.",
                nameof(condition));
        }

        var normalizedNotes =
            string.IsNullOrWhiteSpace(
                condition.Notes)
                ? null
                : condition.Notes.Trim();

        if (normalizedNotes?.Length > 1000)
        {
            throw new ArgumentException(
                "Condition notes cannot exceed 1000 characters.",
                nameof(condition));
        }

        if (combatant.Conditions.Any(
                existing =>
                    string.Equals(
                        existing.Name,
                        normalizedName,
                        StringComparison.OrdinalIgnoreCase)))
        {
            throw new InvalidOperationException(
                $"{normalizedName} is already active.");
        }

        condition.Name =
            normalizedName;

        condition.Notes =
            normalizedNotes;

        combatant.Conditions.Add(
            condition);
    }

    public void RemoveCombatantCondition(
        Guid combatantId,
        Guid conditionId)
    {
        var combatant =
            GetCombatant(
                combatantId);

        var condition =
            combatant.Conditions
                .SingleOrDefault(
                    x =>
                        x.Id ==
                        conditionId);

        if (condition is null)
        {
            return;
        }

        combatant.Conditions.Remove(
            condition);
    }
}