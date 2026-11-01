# Architektura i model danych

## Organizacja programu

Jedna aplikacja konsolowa, bez procesów w tle. Python 3.12+ i układ
`src/` z modułami bezpośrednio w tym katalogu. Setuptools mapuje `src/`
na pakiet `skills_admin`. Entry point: `skills-admin = skills_admin.cli:main`.
Instalacja docelowa przez `pipx install skills-admin` albo
`uv tool install skills-admin`, po publikacji pakietu i sprawdzeniu dostępności nazwy.

| Moduł | Odpowiedzialność |
| --- | --- |
| `cli.py` | `argparse`, walidacja argumentów, wywołania operacji, tekst/JSON i exit codes |
| `agents.py` | Wbudowane profile, wyznaczanie katalogów i wykrywanie programów/konfiguracji bez ich uruchamiania |
| `tui.py` | Interfejs `curses`, nawigacja, formularze i przegląd planu przed użyciem tych samych operacji CLI |
| `library.py` | Instalowanie, odczyt, aktualizowanie i usuwanie skilli |
| `sources.py` | Odczyt lokalnych katalogów i repozytoriów przez program Git |
| `deployments.py` | Wyznaczanie celów, stan, linkowanie, konwersja dawnych kopii i usuwanie wdrożeń |
| `onboarding.py` | Inwentaryzacja, duplikaty i plan jawnego przejęcia istniejących skilli |
| `storage.py` | Stan JSON, blokada, backup i odzyskiwanie operacji |
| `validation.py` | Metadane, dozwolone ścieżki i fingerprint katalogu |

To podział odpowiedzialności, nie obowiązek tworzenia klas lub abstrakcji
dla każdego wiersza. Funkcje i zwykłe struktury danych wystarczają.
Nie budujemy systemu pluginów ani warstwy repozytoriów z jedną implementacją.

Biblioteka standardowa: `argparse`, `pathlib`, `json`, `hashlib`, `shutil`,
`subprocess`, `tempfile`, `difflib`, `uuid`, `datetime`, `fcntl`.
Jedyna planowana zależność wykonawcza: `PyYAML` do bezpiecznego odczytu
frontmatter. Blokadę między procesami na macOS i Linux realizuje `fcntl.flock`.
Bez parsera YAML pisanego ręcznie i bez uzależnienia CLI od frameworka TUI.
TUI używa `curses` z biblioteki standardowej, ładowanego dopiero przy
uruchomieniu trybu interaktywnego. Blokada obejmuje pojedynczą operację,
a nie cały czas otwarcia interfejsu. Operacje Git są synchroniczne i pokazują
komunikat oczekiwania; nie dodajemy procesów w tle.
Testy mogą używać `unittest` i katalogów tymczasowych.

## Katalog danych

```text
~/.skills-admin/
├── state.json
├── library.lock
├── skills/
│   └── code-review/
│       ├── SKILL.md
│       ├── scripts/
│       └── references/
├── transactions/
│   └── <operation-id>/journal.json
└── backups/
    └── <operation-id>/
```

`state.json` zawiera konfigurację, źródła i wdrożenia. Pliki skilla są
zwykłymi plikami do odczytu i edycji. Cache klonów nie jest potrzebny w MVP;
pobrania odbywają się w katalogach tymczasowych usuwanych po operacji.
Metadane menedżera nie trafiają do katalogów wdrożonych skilli.

Katalog danych ma uprawnienia 0700, plik stanu 0600.
Nie zmieniamy uprawnień istniejących katalogów użytkownika.
Przy kopii zachowujemy bit wykonywalności plików, usuwając bity
setuid/setgid. Nie próbujemy przenosić ACL, właścicieli ani atrybutów rozszerzonych.

## Stan wersji 1

Przykład przedstawia strukturę; wartości SHA i hash są skrócone dla czytelności.

```json
{
  "schema_version": 1,
  "agents": {
    "codex": {
      "global_path": "/home/user/.agents/skills",
      "project_path": ".agents/skills"
    },
    "claude-code": {
      "global_path": "/home/user/.claude/skills",
      "project_path": ".claude/skills"
    }
  },
  "skills": {
    "code-review": {
      "description": "Review code changes",
      "source": {
        "kind": "git",
        "url": "https://github.com/example/agent-skills.git",
        "subdir": "skills/code-review",
        "ref": "refs/heads/main",
        "resolved_commit": "<full-commit-sha>"
      },
      "imported_hash": "sha256:<hex>",
      "installed_at": "2026-11-01T12:00:00Z",
      "updated_at": "2026-11-01T12:00:00Z"
    }
  },
  "deployments": [
    {
      "skill": "code-review",
      "agent": "codex",
      "scope": "global",
      "project_root": null,
      "target": "/home/user/.agents/skills/code-review",
      "mode": "symlink",
      "deployed_hash": "sha256:<hex>",
      "deployed_at": "2026-11-01T12:00:00Z"
    }
  ],
  "settings": {
    "onboarding_complete": true,
    "auto_add_agents": false,
    "excluded_agents": []
  }
}
```

Źródło lokalne ma postać `{"kind": "local", "path": "/absolute/path/code-review"}`.
`adopt` zapisuje taki sam typ źródła; nie dodaje rekordu wdrożenia.
Oryginalny katalog pozostaje obcy, nawet jeśli leży u zarejestrowanego agenta.
`setup` jest osobną operacją przejęcia. Po wyborze konkretnych wystąpień
kopiuje payload do stagingu centralnej biblioteki i zastępuje oryginalne
katalogi symlinkami, zachowując backupy. To przeniesienie do centralnego
zarządzania, bez stałych kopii wdrożeniowych. Nowy skill bez upstream ma
źródło `{"kind": "managed", "path": "/original/location", "origins": []}`;
`origins` przechowuje listę przejętych wystąpień, a `path` ślad pochodzenia,
nie ścieżkę aktualizacji. Istniejący upstream Git jest zachowywany.

Nazwa skilla jest unikalnym kluczem biblioteki i nazwą katalogu docelowego.
Brak aliasowania i zmiany nazw w MVP. Kombinacja agent + zakres + kanoniczny
katalog projektu + nazwa skilla + fizyczny cel identyfikuje wdrożenie.
Rekord przejęty ze starszego lub zagnieżdżonego katalogu ma także `root`.
Jeden agent może mieć kilka fizycznych wystąpień tej samej wersji skilla;
każde jest osobnym linkiem. Wspólny fizyczny cel ma jednego właściciela.
Różne rekordy wskazujące ten sam rzeczywisty cel są konfliktem konfiguracji.

`description` jest snapshotem z importu; `show`, `list` i walidacja odczytują
bieżące metadane z pliku, aby uwzględnić edycje ręczne. Rozbieżność nazwy
pliku z kluczem biblioteki blokuje mutacje dotyczące tego skilla.
Nieznana wyższa wersja schematu blokuje operacje; nie resetujemy danych.

## Ścieżki agentów

Domyślne wpisy obejmują osiem profili poniżej. Nie zarządzamy katalogami systemowymi,
skillami wbudowanymi w aplikacje ani instalacjami należącymi do pluginów.
Innych agentów można dodać przez `agents add`.

| Agent | Globalnie | W projekcie |
| --- | --- | --- |
| Codex | `~/.agents/skills` | `.agents/skills` |
| Claude Code | `~/.claude/skills` | `.claude/skills` |
| Antigravity | `~/.gemini/config/skills` | `.agents/skills` |
| OpenCode | `~/.config/opencode/skills` | `.opencode/skills` |
| Gemini CLI | `~/.gemini/skills` | `.gemini/skills` |
| Cursor | `~/.cursor/skills` | `.cursor/skills` |
| Goose | `~/.config/goose/skills` | `.goose/skills` |
| GitHub Copilot | `~/.copilot/skills` | `.github/skills` |

Podstawy: [dokumentacja dostosowania Codex](https://learn.chatgpt.com/docs/customization/overview)
oraz [dokumentacja Claude Code](https://code.claude.com/docs/en/skills).
Są to katalogi obsługiwane przez nasz adapter; nie deklarujemy pełnego modelu
dziedziczenia i wykrywania każdego agenta. Dawne lub niestandardowe ścieżki
można zarejestrować osobnym ID.

Pozostałe ścieżki potwierdzają oficjalne dokumentacje:
[Antigravity](https://antigravity.google/docs/skills/),
[OpenCode](https://opencode.ai/docs/skills/),
[Gemini CLI](https://geminicli.com/docs/cli/skills/),
[Cursor](https://prod.cursor.com/help/customization/skills),
[Goose](https://goose-docs.ai/docs/guides/context-engineering/using-skills/)
i [Copilot](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills).
Profil Goose używa zgodnych wstecznie katalogów własnych tego narzędzia,
aby umożliwić niezależne wdrożenia; aktualny Goose rozpoznaje też `.agents/skills`.
Profil Antigravity używa wspólnego katalogu dla App/CLI/IDE. Samo dodanie
profilu nie migruje plików z dawnych lokalizacji `.gemini/antigravity*/skills`;
kreator może je zinwentaryzować i przejąć po osobnym wyborze użytkownika.

Nowa biblioteka zapisuje wyłącznie profile wybrane w kreatorze lub jawnych
opcjach `init --agent`. `agents discover` dodaje wykryte, brakujące ID,
pomijając wykluczenia z kreatora, z tą samą blokadą i dziennikiem co inne
zmiany metadanych. Jeśli użytkownik włączy `auto_add_agents`, wykrywanie
odbywa się przy kolejnym poleceniu i odświeżeniu TUI; podglądy dry-run
nie uruchamiają tego zapisu. Automatyczne dodanie agenta nie przejmuje skilli.
TUI udostępnia tę operację pod `A`, z podglądem i potwierdzeniem.
Wykrywanie używa PATH, określonych katalogów konfiguracji, znanych nazw
aplikacji macOS i katalogu rozszerzeń VS Code dla Copilota. Nie czyta treści
konfiguracji i nie uruchamia znalezionych programów. Nie wykrywa agentów
nieznanych rejestrowi, a pozostawione pliki mogą dać wynik pozytywny.

Wspólna ścieżka nie oznacza osobnego wdrożenia na każdego agenta.
Jednym fizycznym katalogiem zarządza jeden rekord; w pozostałych zakresach
status wskazuje `shared` i `managed_by`; deploy jest wtedy no-op.
Usunięcie wymaga wskazania właściciela.

## Pierwszy start i przejęcie skilli

Brak `settings.onboarding_complete` w istniejącym stanie oznacza, że nowy
TUI zaproponuje kreator. Odczyt starych danych i headless CLI pozostają możliwe.
Kreator prezentuje wykryte oraz skonfigurowane agenty, pyta o auto-add,
następnie skanuje globalne katalogi wybranych agentów, znane lokalizacje
kompatybilności i podkatalogi. Ukryte katalogi systemowe i pluginy poza tymi
rootami są pomijane. Bez pozytywnej walidacji wystąpienie nie jest przejmowane.

Każde fizyczne wystąpienie to osobny wybór. Rooty będące aliasami tego samego
katalogu dają jedną pozycję z wieloma czytającymi agentami. Duplikat oznacza
tę samą nazwę i hash pełnego payloadu. Różne wersje tej samej nazwy są
oznaczone; do centralnej nazwy można wybrać jedną wersję. Wybranie innej
treści niż już istniejąca biblioteka jest blokowane. Reszta zostaje nietknięta.

Plan jest ponownie sprawdzany pod blokadą po zatwierdzeniu. Zapis ustawień,
centralnych payloadów i linków stanowi jedną odwracalną operację dziennika.
Anulowanie dowolnego etapu przed finalnym zatwierdzeniem nie zmienia danych.
Agentów z istniejącymi wdrożeniami nie można wykluczyć bez wcześniejszego
undeploy. Wykluczone ID nie wracają przez auto-add; nowe skille nigdy nie są
przejmowane automatycznie. Ustawienia są dodatkiem do schematu v1,
a odzyskiwanie nadal czyta dawne dzienniki z jednym celem.

## Odczyt źródła i walidacja

Lokalne wejście musi wskazywać pojedynczy katalog z `SKILL.md`.
Repozytorium Git pobieramy do izolowanego katalogu, rozwiązujemy ref do SHA
i odczytujemy tylko wskazany podkatalog. Nie uruchamiamy submodułów, Git LFS,
hooków ani filtrów konfigurowanych przez pobrane repozytorium. Git jest
wywoływany tablicą argumentów, bez `shell=True`, z timeoutem i wyłączonymi
pytaniami o hasło. Uwierzytelnianie SSH i HTTPS korzysta z konfiguracji Git
użytkownika. Nie zapisujemy tokenów; URL z hasłem lub tokenem jest odrzucany.

Walidator wymaga UTF-8 i frontmatter będącego mapą YAML, parsowanego
bez konstruowania obiektów. Odrzuca powtórzone klucze, nadmierną głębokość
i aliasy YAML; limit `SKILL.md` wynosi 1 MiB.
Minimalne wymagania formatu wynikają z [Agent Skills](https://agentskills.io/specification):
nazwa 1–64 znaków, małe litery ASCII, cyfry i pojedyncze myślniki,
bez myślnika na początku/końcu, zgodna z katalogiem; niepusty tekstowy opis
do 1024 znaków. Nieznane pola są zachowywane bez interpretowania.
Pozostałe standardowe pola opcjonalne są sprawdzane według wskazanej specyfikacji;
rozszerzenia agentów nie są wykonywane ani przenoszone do konfiguracji programu.

Reguły własne menedżera:

- Tylko zwykłe pliki i katalogi; symlinki wewnątrz źródła, urządzenia i FIFO
  są odrzucane. Sam korzeń lokalnego źródła może być linkiem: rozwiązujemy go raz.
- Ścieżka `--path` musi pozostać wewnątrz repozytorium po normalizacji.
- Nie kopiujemy metadanych `.git`; reszta zawartości jest walidowana i kopiowana.
- Limit jednego skilla: 100 MiB i 10 000 plików. Przekroczenie daje błąd,
  bez częściowego importu; w MVP nie ma opcji omijania limitu.
- Kolizje nazw po normalizacji Unicode NFC i bez rozróżniania wielkości liter
  są odrzucane także na Linux. Zapobiega to utracie plików przy przenoszeniu
  biblioteki na typowy system plików macOS. Nie narzucamy reguł nazw Windows.
- Katalog biblioteki, źródło i cele nie mogą nachodzić na siebie w sposób,
  który tworzy rekurencję kopiowania. Cel nie może leżeć wewnątrz źródła.
- Katalog główny agenta może być jawnie skonfigurowanym symlinkiem;
  zapisujemy jego rozwiązaną ścieżkę. Zmiana rozwiązania przed operacją
  jest konfliktem, a nie powodem do zapisania w nowym miejscu.

Nie skanujemy skilla antywirusem i nie oceniamy semantycznie instrukcji.
Walidacja oznacza poprawną strukturę, nie gwarancję zaufania do autora.

## Hash i wykrywanie zmian

Fingerprint to SHA-256 deterministycznego strumienia rekordów: względna
ścieżka UTF-8 z separatorem `/`, rodzaj wpisu, bit wykonywalności POSIX
i bajty pliku, każdy element poprzedzony długością. Rekordy sortowane
po ścieżce; uwzględniamy też puste katalogi. Pomijamy wyłącznie `.git`.
Nie normalizujemy końców linii; stosujemy ten sam algorytm na macOS i Linux.

`imported_hash` opisuje ostatnio przyjętą zawartość źródła.
`deployed_hash` opisuje zawartość kopii w chwili wdrożenia.
Hash bieżącej biblioteki i celu wyliczamy podczas kontroli, a nie ufamy mtime.

| Stan wdrożenia | Warunek |
| --- | --- |
| `absent` | Nie ma rekordu ani celu dla wybranego skilla. |
| `managed` | Rekord i cel istnieją; kopia odpowiada `deployed_hash` i bibliotece lub link prowadzi do biblioteki. |
| `shared` | Link do biblioteki jest prawidłowy, a fizycznym celem zarządza rekord innego wybranego agenta. |
| `outdated` | Kopia odpowiada `deployed_hash`, ale biblioteka ma inną zawartość. |
| `modified` | Zarządzana kopia różni się od `deployed_hash`, także gdy biblioteka też się zmieniła. |
| `missing` | Jest rekord, ale nie ma celu; dla linków rozróżniamy sam link od jego referenta. |
| `unmanaged` | Jest cel bez rekordu, nawet jeśli wygląda identycznie. |
| `conflict` | Cel zmienił typ, link prowadzi gdzie indziej lub ścieżka nie odpowiada konfiguracji. |

Przy kolizji warunków pierwszeństwo ma `conflict`, następnie `missing`,
`modified`, `outdated`, `managed`. Wadliwy `SKILL.md` jest dodatkowym błędem
walidacji i blokuje wdrożenie. Status zwraca także `library_modified`,
niezależnie od stanu wdrożenia. Link o poprawnym celu, ale brakującym
referencie ma stan `conflict` i diagnostykę uszkodzonej biblioteki.

## Spójność i przerwanie operacji

MVP dopuszcza jeden proces zapisujący w danej bibliotece. Blokada systemowa
obejmuje końcową walidację, plan i całą mutację. Nie polegamy na samym
istnieniu `library.lock` ani na PID do uznania biblioteki za zajętą.
Limit oczekiwania wynosi 5 sekund. Kontrole stanu i `--dry-run` również
korzystają z tej blokady, żeby nie oglądać częściowej mutacji.

1. Pobrać i zwalidować wejście w stagingu; pobieranie może poprzedzać blokadę.
2. Po uzyskaniu blokady ponownie sprawdzić stan źródła, biblioteki i celu.
3. Zapisać dziennik z planem, stanem sprzed operacji, ścieżkami i hashami.
   Dziennik musi być trwale zapisany przed pierwszą modyfikacją.
4. Przygotować wszystkie payloady i symlinki obok ich celów, przed pierwszą
   podmianą. Następnie przenosić stare cele do backupów obok nich i aktywować
   nowe wersje. Dziennik obejmuje dowolną liczbę rozłącznych celów.
5. Zapisać nowy `state.json` przez plik tymczasowy, flush, fsync i `os.replace`.
6. Oznaczyć dziennik jako ukończony; zachować backupy odrzuconych zmian
   w `backups/<id>` przed posprzątaniem backupów tymczasowych.

Zapis plików i JSON nie stanowi wspólnej transakcji systemowej.
Dziennik zapewnia możliwość odtworzenia, nie obietnicę jednoczesnej widoczności
wszystkich plików dla działającego agenta. Podczas wymiany katalog może być
krótko niedostępny. Katalogi wdrożeń mogą leżeć na innym dysku niż biblioteka;
dlatego podmiana i backup roboczy odbywają się przy celu.

Po błędzie próbujemy wycofać operację. Po awarii zasilania lub wymuszonym
zakończeniu procesu niedokończony dziennik blokuje kolejne mutacje.
Odczyt diagnostyczny jest dostępny. `doctor --recover --yes` pod blokadą
przywraca stan sprzed operacji, również gdy nowy JSON został już zapisany.
Najpierw weryfikuje wszystkie cele i backupy, zanim zacznie odtwarzać którykolwiek.
Jeśli użytkownik zmienił pliki po awarii, recovery odmawia ich nadpisania
i wskazuje ścieżki oraz zachowane backupy do ręcznego rozstrzygnięcia.
Powtórzenie recovery po sukcesie jest no-op.

Nie gwarantujemy bezpieczeństwa przy jednoczesnej edycji tych samych plików
przez zewnętrzny proces; przed zastąpieniem ponownie porównujemy hash.
Blokada dotyczy jednej biblioteki, dlatego w MVP jeden katalog agenta powinien
być zarządzany przez jedną bibliotekę. Nie wspieramy katalogu danych na NFS
ani współdzielenia `state.json` między komputerami.

Backupy nie są automatycznie usuwane w MVP; wynik operacji podaje ich ścieżkę.
Użytkownik może je usunąć ręcznie po sprawdzeniu. Logi diagnostyczne
nie zapisują treści skilli, sekretów ani pełnego środowiska procesu.
