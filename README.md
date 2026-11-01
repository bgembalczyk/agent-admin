# skills-admin

CLI w Pythonie do zarządzania skillami agentów AI na macOS i Linux.
Jedna biblioteka, lokalne źródła i Git, wdrożenia globalne i projektowe,
kopie i symlinki, kontrola zmian, aktualizacje oraz odzyskiwanie po awarii.
Wymagany Python 3.12+. Git jest potrzebny wyłącznie dla źródeł Git.

## Tryb interaktywny

```bash
skills-admin
# albo jawnie:
skills-admin tui
```

Bez podkomendy program otwiera TUI, jeśli stdin i stdout są terminalem.
Przy pierwszym uruchomieniu proponuje inicjalizację biblioteki; można anulować.
TUI używa standardowego `curses`, bez dodatkowych zależności.

Strzałki lub `j`/`k` wybierają skill, Enter otwiera `SKILL.md`.
`/` filtruje listę, `a` zmienia agenta, `p` ustawia projekt (pusta ścieżka
przywraca zakres globalny), `m` przełącza metodę copy/symlink.
`A` wykrywa i proponuje dodanie brakujących agentów do istniejącej biblioteki.
`i` instaluje skill, `d` wdraża, `x` usuwa wdrożenie, `u` aktualizuje,
a `D` usuwa skill z biblioteki. Zmiany wymagają przeglądu planu
i potwierdzenia klawiszem `y`. `?` pokazuje wszystkie skróty, `q` zamyka TUI.
Minimalny rozmiar terminala: 72 kolumny i 14 wierszy.

Istniejące podkomendy działają bez interakcji. `--json` oraz przekierowanie
wejścia/wyjścia nie uruchamiają TUI automatycznie; wymagają podkomendy.
Opcje globalne podawaj przed `tui`, np.:

```bash
skills-admin --home /tmp/test-skills --offline tui
```

## Instalacja z repozytorium

```bash
uv tool install .
skills-admin --help
```

Alternatywnie: `pipx install .`. Pakiet nie został jeszcze opublikowany w PyPI.
Do pracy nad kodem:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/skills-admin --help
```

## Pierwsze użycie

```bash
skills-admin init
skills-admin agents list
skills-admin skills install ./my-skill
skills-admin skills show my-skill --content
skills-admin skills deploy my-skill --agent codex --global --dry-run
skills-admin skills deploy my-skill --agent codex --global
skills-admin skills status --agent codex --global
```

`./my-skill/SKILL.md` musi zawierać frontmatter YAML, np.:

```markdown
---
name: my-skill
description: Review changes before committing code.
---
Read the diff and report concrete issues.
```

Instalacja dodaje skill tylko do biblioteki. `deploy` domyślnie tworzy kopię.
Opcja `--mode symlink` udostępnia bieżącą bibliotekę, więc jej edycje
i aktualizacje są od razu widoczne przez link.

```bash
skills-admin skills install https://github.com/example/agent-skills.git --path skills/code-review --ref main
skills-admin skills deploy code-review --agent claude-code --project /work/app
skills-admin skills check code-review
skills-admin skills diff code-review --upstream
skills-admin skills update code-review
skills-admin --json skills status --agent claude-code --project /work/app
```

URL Git w przykładzie jest przykładowy. Obsługiwane są HTTPS i `ssh://`,
z końcówką `.git`. Do innej ścieżki agenta użyj `agents add`.
Opcje globalne (`--home`, `--json`, `--offline`) podawaj przed podkomendą.

## Obsługiwane agenty

| ID | Globalnie | W projekcie |
| --- | --- | --- |
| `codex` | `~/.agents/skills` | `.agents/skills` |
| `claude-code` | `~/.claude/skills` | `.claude/skills` |
| `antigravity` | `~/.gemini/config/skills` | `.agents/skills` |
| `opencode` | `~/.config/opencode/skills` | `.opencode/skills` |
| `gemini-cli` | `~/.gemini/skills` | `.gemini/skills` |
| `cursor` | `~/.cursor/skills` | `.cursor/skills` |
| `goose` | `~/.config/goose/skills` | `.goose/skills` |
| `github-copilot` | `~/.copilot/skills` | `.github/skills` |

Nowa biblioteka otrzymuje wszystkie osiem profili. Do już istniejącej dodaj
wykryte narzędzia bez zmiany własnych ścieżek i wdrożeń:

```bash
skills-admin agents discover --dry-run
skills-admin agents discover
skills-admin agents list
skills-admin skills deploy my-skill --agent opencode --global
```

Wykrywanie sprawdza programy w PATH, znane katalogi konfiguracji, aplikacje
w `/Applications` i `~/Applications` oraz rozszerzenie Copilota w VS Code.
Nie uruchamia agentów ani nie czyta ich sekretów. `agents list` pokazuje
oddzielnie wykrycie programu/konfiguracji i istnienie katalogu skilli;
JSON zawiera również `builtin`, `detected` oraz `evidence`.
Pozostawiona konfiguracja może nadal dawać pozytywny wynik wykrywania.

Codex i Antigravity współdzielą projektowe `.agents/skills`. Skill wdrożony
tam raz może być czytany przez oba narzędzia. Menedżer zachowuje jednego
właściciela wdrożenia: ponowna próba zarządzania tym samym celem pod innym
agentem daje konflikt z polem `managed_by` w JSON. Własne ścieżki obsługuje
`agents add`/`agents set`.

Profile obejmują natywny format `SKILL.md`; nie konwertujemy skilli na
inne formaty instrukcji, np. pliki kontekstu Aidera. Źródła i uwagi
o zgodności znajdują się w [architekturze](docs/03-architektura.md#ścieżki-agentów).

## Dane i ochrona plików

Dane trafiają do `~/.skills-admin`; można użyć `SKILLS_ADMIN_HOME`
albo `skills-admin --home /inna/sciezka ...`. Katalogi agentów powstają
dopiero przy wdrożeniu. Obce katalogi nie są przejmowane ani nadpisywane.
Ręczne zmiany blokują aktualizację lub wdrożenie do czasu jawnego zastąpienia
z backupem. Wszystkie komendy mutujące mają `--dry-run`.

```bash
skills-admin doctor
skills-admin doctor --recover --dry-run
skills-admin doctor --recover --yes
```

Odzyskiwanie wycofuje przerwaną operację. Odmawia nadpisania zmienionej
po awarii zawartości celu. Backupy pozostają w katalogu danych, a ich ścieżki
są podawane w wyniku operacji. Nie są automatycznie czyszczone.
Jeden katalog agenta powinien być zarządzany przez jedną bibliotekę.
Nie wspieramy współdzielenia katalogu danych przez NFS ani równoczesnej
edycji tych samych plików przez inny proces podczas zapisu.

## Testy

Po instalacji pakietu:

```bash
python -m unittest discover -s tests -v
```

Testy korzystają z katalogów tymczasowych i lokalnego Git, bez sieci
i bez zmian w prawdziwych katalogach agentów. Obejmują też zabicie procesu
w trzech punktach transakcji. Workflow CI uruchamia je na macOS i Linux,
na Pythonie 3.12 i 3.14.

## Dokumenty

| Plik | Zawartość |
| --- | --- |
| [Zakres produktu](docs/01-produkt.md) | Cele, inspiracja, wymagania i granice MVP |
| [Kontrakt CLI](docs/02-cli.md) | Polecenia, przykłady, JSON i błędy |
| [Architektura i dane](docs/03-architektura.md) | Biblioteka, źródła, wdrożenia i bezpieczeństwo zapisu |
| [Plan i odbiór](docs/04-plan-i-odbior.md) | Etapy implementacji oraz sprawdzalne scenariusze |

Dokumenty określają kontrakt wersji 0.1 i dalszy rozwój. Presety, tagi,
archiwa, marketplace i synchronizacja między komputerami pozostają poza MVP.
Stan dokumentacji: 2026-11-01.

## Założenia

Pierwsza wersja obsługuje lokalne katalogi, repozytoria Git, osiem
wbudowanych profili agentów oraz własne ścieżki. Instalacja do biblioteki
i udostępnienie agentowi to oddzielne operacje. Domyślną metodą
udostępnienia jest kopia; symlink wymaga jawnego wyboru.

Nie zakładamy kompatybilności z bazą ani konfiguracją Skills Managera.

## Inspiracja i źródła

[Skills Manager](https://github.com/xingkongliang/skills-manager) jest punktem
odniesienia funkcjonalnego. Jego README opisuje także istniejący CLI w Rust;
celem tutaj jest samodzielny pakiet Pythonowy.

Format wejściowy określa [Agent Skills](https://agentskills.io/specification).
Ścieżki agentów należy traktować jako osobną, wersjonowaną konfigurację,
ponieważ różne narzędzia mogą zmieniać zasady wykrywania skilli.
