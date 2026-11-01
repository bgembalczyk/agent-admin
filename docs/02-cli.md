# Kontrakt CLI

Interfejs wersji 0.1. Polecenie: `skills-admin`.
Nazwy poleceń i komunikaty programu są po angielsku; dokumentacja po polsku.

## Wspólne reguły

Opcje globalne występują przed podkomendą:

```text
skills-admin [--home PATH] [--json] [--offline] COMMAND ...
skills-admin --help
skills-admin --version
skills-admin [--home PATH] [--offline] tui
```

Bez podkomendy, z terminalem na stdin i stdout i bez `--json`, program
otwiera TUI. Jawne `tui` również wymaga terminala i odrzuca `--json`.
Bez terminala albo z `--json` brak podkomendy jest błędem argumentów.
Interfejs używa tych samych poleceń i blokad co CLI. Każda mutacja jest
poprzedzona planem `--dry-run` i potwierdzeniem `y`; nie trzyma blokady
biblioteki podczas oczekiwania na decyzję użytkownika.

`--home` wybiera cały katalog danych. Kolejność: opcja CLI,
`SKILLS_ADMIN_HOME`, `~/.skills-admin`. Względna ścieżka jest liczona od CWD.
Inicjalizacja jest jawna; inne komendy wymagają istniejącej biblioteki.
`--help` i `--version` działają bez inicjalizacji.

Komendy mutujące przyjmują `--dry-run`. Obliczają i walidują plan bez
zapisu biblioteki, konfiguracji ani katalogów agentów. Odczyt źródła Git
może korzystać z sieci i usuwalnego katalogu tymczasowego. `--offline`
zabrania sieci; w MVP operacje wymagające pobrania Git kończą się wtedy błędem.

Program nie pyta interaktywnie o brakujące argumenty. Usuwanie, odzyskiwanie
i jawne odrzucenie zmian wymagają `--yes`; `--dry-run` nie wymaga tego flagu.
`--yes` nie omija konfliktów, uprawnień ani walidacji.

## Biblioteka i agenci

| Polecenie | Zachowanie |
| --- | --- |
| `setup` | Interaktywny wybór agentów, auto-add i istniejących skilli do przejęcia; wymaga terminala. |
| `init [--agent ID ...] [--auto-add-agents]` | W terminalu bez opcji uruchamia kreator. W trybie nieinteraktywnym zapisuje tylko jawnie wskazane profile; bez `--agent` rejestr jest pusty. Powtórzenie jest no-op. |
| `agents list` | Pokazuje ID, ścieżki, wykrycie narzędzia i istnienie katalogu skilli; JSON zawiera dowody wykrycia. |
| `agents discover [--dry-run]` | Dodaje brakujące wykryte profile wbudowane. Zachowuje istniejące wpisy, ścieżki i wdrożenia; nie tworzy katalogów agentów. |
| `agents add ID --global-path PATH [--project-path RELPATH]` | Rejestruje własnego agenta. ID musi być unikalne. |
| `agents set ID --global-path PATH [--project-path RELPATH]` | Zmienia konfigurację; odmawia przy istniejących wdrożeniach danego agenta. |
| `doctor` | Sprawdza stan, ścieżki, blokady, Git i niedokończone operacje; bez napraw. |
| `doctor --recover --yes` | Odtwarza stan sprzed przerwanej transakcji według dziennika. |

`--project-path` jest ścieżką względną katalogu skilli wewnątrz projektu,
bez `..`; globalna ścieżka po normalizacji jest absolutna. Dodanie agenta
nie tworzy jego katalogów i nie wdraża skilli.

## Instalacja i inspekcja

```bash
skills-admin init --agent codex
skills-admin skills install ./my-skill
skills-admin skills install https://github.com/example/agent-skills.git --path skills/code-review --ref main
skills-admin skills list --query review
skills-admin skills show code-review
skills-admin skills show code-review --content
skills-admin skills validate ./my-skill
```

| Polecenie | Szczegóły |
| --- | --- |
| `skills install SOURCE [--path RELPATH] [--ref REF]` | Dodaje jeden skill. `--path` i `--ref` dotyczą wyłącznie Git. |
| `skills list [--query TEXT]` | Wyszukuje bez rozróżniania wielkości liter w nazwie i opisie; sortuje po nazwie. |
| `skills show NAME [--content]` | Metadane, źródło, hash, ścieżka; `--content` dodaje tekst `SKILL.md`. |
| `skills validate PATH` | Odczytuje pojedynczy lokalny skill i raportuje naruszenia; działa bez `init`. |
| `skills adopt PATH` | Kopiuje jeden istniejący skill do biblioteki, zachowując katalog wejściowy. |
| `skills remove NAME --yes` | Usuwa skill z biblioteki; odmawia, jeśli istnieje jakikolwiek rekord wdrożenia. |

Git: HTTPS `https://.../*.git` oraz SSH `ssh://.../*.git`.
Brak składni `owner/repo`, URL `tree/branch/...`, skrótów marketplace
i instalowania wielu skilli jednym poleceniem w MVP. Repozytorium bez
`SKILL.md` w wybranej ścieżce daje błąd ze wskazaniem potrzeby `--path`.
Domyślne `--ref` oznacza domyślną gałąź remote, zapisaną potem jako śledzona gałąź.

Nazwa jest pobierana z metadanych. Ta sama nazwa, zawartość i źródło
oznaczają no-op. Inne źródło albo zawartość pod istniejącą nazwą dają
`NAME_CONFLICT`; instalacja niczego nie zastępuje. Aktualizację wykonuje `update`.

## Wdrożenia

```bash
skills-admin skills deploy code-review --agent codex --global --dry-run
skills-admin skills deploy code-review --agent codex --global
skills-admin skills deploy code-review --agent claude-code --project /work/app --mode symlink
skills-admin skills status --agent codex --global
skills-admin skills diff code-review --agent codex --global
skills-admin skills undeploy code-review --agent codex --global --yes
```

`deploy`, `undeploy` i porównanie wdrożenia wymagają dokładnie jednego
`--agent ID` i dokładnie jednego zakresu: `--global` albo `--project PATH`.
Projekt musi istnieć; jego katalog skilli może zostać utworzony przy wdrożeniu.
Nie ma niejawnego wykrywania repozytorium ani wyboru wszystkich agentów.

`deploy NAME [--mode symlink]` tworzy wyłącznie symlink. `--mode copy`
jest błędem argumentów. Powtórzenie identycznego wdrożenia jest no-op.
Stara zarządzana kopia zostaje zamieniona na symlink z zachowaniem backupu;
zmieniona kopia wymaga `--replace --yes`. Obcy katalog daje `TARGET_CONFLICT`,
także z `--replace`; jego przejęcie następuje wyłącznie przez kreator `setup`.
Wspólny prawidłowy link należący do innego agenta daje `shared` i no-op
przy deploy, a usuwanie wymaga wskazania jego właściciela.

`undeploy NAME` usuwa wyłącznie zarządzane wdrożenie. Zmieniona kopia wymaga
`--replace --yes` i backupu. Podmieniony symlink jest konfliktem.
Brak plików z istniejącym rekordem pozwala usunąć sam rekord.
Brak zarówno rekordu, jak i plików jest no-op; obce pliki pozostają konfliktem.
Jeśli kreator przejął kilka zgodnych lokalizacji dla tego samego agenta
i skilla, `undeploy` obejmuje wszystkie ich rekordy w danym zakresie;
podgląd wymienia każdy cel osobno. Status pokazuje także przejęte katalogi
zagnieżdżone i starsze lokalizacje.

`skills status [NAME] --agent ID (--global | --project PATH)` porównuje
rejestr i katalog docelowy. Bez `NAME` pokazuje także obce skille.
Odczyt statusu nie przejmuje własności żadnych plików.

## Aktualizacje i różnice

```bash
skills-admin skills check code-review
skills-admin skills diff code-review --upstream
skills-admin skills update code-review --dry-run
skills-admin skills update code-review
skills-admin skills deploy code-review --agent codex --global
```

- `check NAME` sprawdza źródło i porównuje hash zawartości wybranego skilla.
- `diff NAME --upstream` porównuje bibliotekę z bieżącym źródłem.
- `diff NAME --agent ID SCOPE` porównuje bibliotekę z wdrożeniem.
- `update NAME` pobiera tę samą ścieżkę i zapisany ref; nie zmienia źródła.
- Lokalny katalog można ponownie odczytać, jeśli nadal istnieje.
- Pełny commit SHA przypina źródło; aktualizacja ponownie odczytuje ten commit.
  Tag jest rozwiązywany ponownie, a ewentualna zmiana SHA jest raportowana.
- Jeśli biblioteka różni się od hasha ostatniego importu, aktualizacja odmawia.
  `--discard-local --yes` pozwala zachować backup i przyjąć źródło.
- Zmiana nazwy w metadanych źródła daje konflikt i wymaga osobnej instalacji.
- Udana aktualizacja zmienia bibliotekę; raport wskazuje kopie do odświeżenia
  i symlinki, których zawartość właśnie się zmieniła.
- Dla źródła `managed`, utworzonego przez kreator bez zewnętrznego upstream,
  check/update/diff upstream zwracają `NO_UPSTREAM` (exit 3).
- Różnice plików tekstowych mają postać unified diff; binarne, dodane
  i usunięte pliki są wymienione bez zrzutu zawartości binarnej.

## Wyniki i błędy

Tryb tekstowy: wyniki na stdout, diagnostyka na stderr. Brak kolorów
i animacji przy przekierowaniu wyjścia. Ścieżki ze spacjami są obsługiwane.
Tryb `--json`: dokładnie jeden dokument JSON na stdout, także przy błędzie;
stderr nie zawiera danych wymaganych do interpretacji wyniku.
Wymóg obejmuje błędy parsowania argumentów; `--help` pozostaje tekstem.

```json
{
  "schema_version": 1,
  "ok": true,
  "data": {"skill": "code-review", "changed": false, "dry_run": true, "actions": []},
  "warnings": []
}
```

```json
{
  "schema_version": 1,
  "ok": false,
  "error": {
    "code": "TARGET_CONFLICT",
    "message": "Target is not managed by skills-admin",
    "details": {"path": "/work/app/.claude/skills/code-review"}
  },
  "warnings": []
}
```

`agents discover` zwraca także listy ID `detected` i `added`. Lista agentów
zawiera `builtin`, `detected` (null dla własnych profili) i `evidence`:
tablicę obiektów z `kind` i `path`. Są to sygnały obecności, bez oceny wersji
ani uruchamiania agentów. Status wdrożenia zawiera `managed_by`, aby wskazać
właściciela wspólnego celu, np. projektowego `.agents/skills`.

Każda mutacja zwraca `changed`, `dry_run` i listę `actions` (typ, ścieżka,
przyczyna). Podgląd ma `changed: false`; planowane zmiany opisuje `actions`.
Lista statusu zawiera `name`, `state`, `agent`, `scope`, `target`, `mode`.
`diff` w JSON zwraca tablicę plików z typem zmiany i opcjonalnym patchem.

| Exit | Znaczenie | Przykładowe `error.code` |
| --- | --- | --- |
| 0 | Sukces, również no-op, dostępna aktualizacja i znalezione różnice | — |
| 1 | Nieoczekiwany błąd wewnętrzny | `INTERNAL_ERROR` |
| 2 | Argumenty lub walidacja | `INVALID_ARGUMENT`, `INVALID_SKILL`, `CONFIRMATION_REQUIRED` |
| 3 | Brak zasobu lub inicjalizacji | `NOT_FOUND`, `NOT_INITIALIZED` |
| 4 | Konflikt lub utrata spójności | `TARGET_CONFLICT`, `NAME_CONFLICT`, `LOCAL_CHANGES`, `RECOVERY_REQUIRED` |
| 5 | System plików i uprawnienia | `IO_ERROR`, `PERMISSION_DENIED`, `SYMLINK_UNAVAILABLE` |
| 6 | Git lub sieć | `GIT_ERROR`, `NETWORK_ERROR`, `OFFLINE` |
| 7 | Biblioteka zajęta | `LOCKED` |

`doctor` zwraca 4 dla wykrytej niespójności; niedostępny Git to ostrzeżenie,
jeśli biblioteka nie ma źródeł Git. Nieudana walidacja nie zwraca 0.
