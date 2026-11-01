# Plan wdrożenia i kryteria odbioru

## Etapy MVP

Każdy etap kończy się działającym fragmentem CLI. Testy korzystają z
tymczasowego `--home`, katalogów projektów i lokalnych repozytoriów Git;
nigdy z prawdziwych skilli użytkownika.

| Etap | Zakres | Dowód ukończenia |
| --- | --- | --- |
| 1. Pakiet i odczyt | Entry point, `init`, `agents list`, JSON, walidacja i odczyt stanu | CLI działa po instalacji w czystym środowisku Python 3.12. |
| 2. Biblioteka lokalna | `install`, `list`, `show`, `adopt`, `remove`, hash i bezpieczny zapis | Pełny cykl lokalnego skilla oraz odmowa kolizji i niepoprawnego wejścia. |
| 3. Wdrożenia | Agenci, global/projekt, symlinki, status, diff i undeploy | Cykl wdrożenia w obu zakresach z ochroną ręcznych zmian i obsługą dawnych kopii. |
| 4. Źródła Git | Ref, ścieżka, check, diff, update oraz ponowny import lokalny | Aktualizacja z lokalnego testowego remote bez dostępu do GitHub. |
| 5. Odporność i wydanie | Recovery, konkurencja procesów, pomoc i instrukcja instalacji | Przechodzą kryteria poniżej na macOS i Linux. |

Mechanizmy blokady i dziennika powstają wraz z pierwszym zapisem w etapie 2;
etap 5 weryfikuje je przy wszystkich operacjach. Nie odkładamy ochrony danych
do końca implementacji.

## Scenariusze odbioru MVP

| ID | Warunki i działanie | Oczekiwany wynik | Wymagania |
| --- | --- | --- | --- |
| A-01 | `init` w pustym `--home`, następnie powtórzenie | Poprawny stan v1; drugie wywołanie nic nie zmienia; katalogi agentów nietknięte. | F-01 |
| A-02 | Instalacja lokalnego skilla z zasobami i skryptem | Pełna zawartość w bibliotece, zapisane źródło i hash, brak wdrożenia. | F-02 |
| A-03 | Powtórny import identycznego źródła, potem innej zawartości o tej nazwie | Najpierw no-op, potem konflikt; biblioteka nie zostaje zastąpiona. | F-02 |
| A-04 | Pusty opis, błędna nazwa, brak frontmatter lub zduplikowany klucz YAML | Błąd walidacji; brak częściowego wpisu i plików. | F-04 |
| A-05 | Lista z filtrem, show z treścią, brakująca nazwa | Stabilne sortowanie, poprawna treść i metadane; brak zasobu daje exit 3. | F-03 |
| A-06 | Instalacja ze wskazanej ścieżki i gałęzi Git | Zaimportowany wyłącznie skill; zapisany pełny SHA oraz śledzony ref. | F-02 |
| A-07 | Deploy globalnie i do projektu ze spacjami w ścieżce | Powstają symlinki; powtórzenie jest no-op. `--mode copy` daje exit 2. | F-05, F-06 |
| A-08 | Deploy symlinka i zmiana biblioteki | Link wskazuje bibliotekę; agent widzi nowe pliki bez ponownego kopiowania. | F-06 |
| A-09 | Brak możliwości utworzenia symlinka | Exit 5, brak automatycznej kopii i brak fałszywego rekordu wdrożenia. | F-06 |
| A-10 | Obcy cel, następnie deploy z `--replace --yes` | Konflikt, oryginał identyczny bajtowo. | F-05, F-07 |
| A-11 | Edycja zarządzanej kopii, status i ponowny deploy | `modified`, odmowa; dopiero `--replace --yes` zapisuje backup i podmienia. | F-07 |
| A-12 | Usunięty cel, obcy skill i link skierowany gdzie indziej | Status odpowiednio `missing`, `unmanaged`, `conflict`; bez napraw i przejęć. | F-07 |
| A-13 | Aktualizacja biblioteki przy starej niezmienionej kopii | Status `outdated`; deploy konwertuje kopię do symlinka z backupem. | F-06, F-09 |
| A-14 | Nowy commit zmienia skill; check, diff, update | Check bez zapisu, diff z plikami, update tylko biblioteki; kopie niezmienione. | F-08, F-09 |
| A-15 | Nowy commit zmienia inny katalog, a wskazany skill pozostaje ten sam | Check nie zgłasza aktualizacji treści tego skilla. | F-09 |
| A-16 | Ręczna edycja biblioteki przed update | Odmowa; `--discard-local --yes` zachowuje backup i importuje źródło. | F-09 |
| A-17 | Adopt z katalogu agenta, potem próba deploy w to samo miejsce | Import bez zmian oryginału; deploy odmawia, bo oryginał jest obcy. | F-10 |
| A-18 | Próba remove wdrożonego skilla, następnie undeploy i remove | Najpierw odmowa; po usunięciu rekordów wdrożeń usunięcie biblioteki działa. | F-05 |
| A-19 | Każda mutacja wykonana z `--dry-run` | Plan zgodny z późniejszą operacją; brak zmian w danych i celach. | F-11 |
| A-20 | Sukces, konflikt, błąd argumentów i brak potwierdzenia w trybie JSON | Jeden parsowalny dokument stdout, spójne kody i brak tracebacka w danych. | F-11 |
| A-21 | Dwa procesy mutujące ten sam `--home` | Jeden czeka lub dostaje exit 7; brak utraconego wpisu lub częściowego wdrożenia. | F-12 |
| A-22 | Przerwanie po backupie celu, po jego wymianie i po zapisie stanu | Niedokończona operacja wykryta; recovery przywraca stan sprzed każdej awarii. | F-12 |
| A-23 | Edycja celu po awarii, następnie recovery | Odmowa nadpisania, zachowane pliki i wskazany backup. | F-12 |
| A-24 | Brak sieci, zły ref, brak Git albo uprawnień zapisu | Czytelny błąd właściwej kategorii; dotychczasowe dane niezmienione. | F-09, F-12 |
| A-25 | Symlink wewnątrz źródła, `--path ../outside`, FIFO lub przekroczony limit | Odrzucenie przed importem; brak odczytu/kopii poza zatwierdzonym źródłem. | F-04 |
| A-26 | Własny agent ze ścieżką globalną i projektową | Taki sam cykl wdrożenia jak dla agentów wbudowanych. | F-05 |
| A-27 | Brak `--agent`, dwa zakresy lub brak zakresu w deploy | Exit 2 i brak zapisów. | F-05, F-11 |
| A-28 | Dane mają nieznaną wersję schematu | Błąd, brak resetu i niejawnej migracji. | F-12 |
| A-29 | Uruchomienie bez argumentów w terminalu oraz jawne `tui` | Interaktywna lista; nawigacja, podgląd i wyjście przywracają terminal. | F-13 |
| A-30 | Deploy w TUI, anulowanie planu, ponowny deploy z potwierdzeniem | Anulowanie niczego nie zmienia; potwierdzenie zapisuje poprawne wdrożenie. | F-13 |
| A-31 | Brak podkomendy bez terminala lub z JSON, jawne TUI bez terminala | Exit 2; JSON pozostaje jednym dokumentem bez sekwencji sterujących terminala. | F-13 |
| A-32 | Ręcznie zmieniony cel i operacja TUI | Ten sam konflikt co w CLI; brak obejścia ochrony danych. | F-13 |
| A-33 | Wdrożenie każdego wbudowanego profilu globalnie i projektowo | Poprawne katalogi, stan `managed` oraz bezpieczne usunięcie wdrożenia. | F-14 |
| A-34 | Wykrywanie, podgląd i dwukrotne `agents discover` przy własnych ścieżkach | Dodane tylko brakujące wykryte ID, bez zmian konfiguracji i katalogów agentów; powtórzenie no-op. | F-14 |
| A-35 | Wspólny cel Codex i Antigravity w jednym projekcie | Status `shared` wskazuje właściciela; ponowny deploy nic nie zmienia. | F-14 |
| A-36 | Pierwszy start w terminalu i anulowanie każdego kroku | Wybór agentów, auto-add, przegląd skilli i finalny plan; anulowanie nie zmienia plików ani ustawień. | F-15 |
| A-37 | Dwie identyczne instancje i jedna odmienna wersja tej samej nazwy | Widać duplikaty i konflikt; przejęte wybrane kopie stają się linkami do jednego payloadu, pominięte pozostają bez zmian. | F-15 |
| A-38 | Auto-add wyłączone/włączone i świadomie wykluczony agent | Tylko włączona polityka dodaje nowe ID; wykluczenia pozostają, istniejące skille nowego agenta nie są przejmowane. | F-15 |
| A-39 | Zabicie procesu po przygotowaniu, podmianach i zapisie stanu migracji | Recovery przywraca wszystkie oryginały i ustawienia; edycja jednego celu blokuje rollback przed zmianą pozostałych. | F-12, F-15 |

Weryfikacja przerwań używa kontrolowanego zatrzymania procesu w punktach
zapisu. Sama symulacja wyjątku nie wystarcza do dowodu odzyskania po awarii.
Testy Git korzystają ze zwykłego repozytorium testowego jako remote;
transport lokalny jest dostępny wewnętrznie w testach, bez rozszerzania
publicznego kontraktu źródeł CLI.

## Warunki wydania 0.1

- F-01–F-15 mają pokrycie w scenariuszach i przechodzą w izolowanym środowisku.
- Dokumentacja `--help` zgadza się z kontraktem CLI, przykładami i JSON.
- Żadna komenda nie wymaga uruchomionej aplikacji desktopowej ani Node.js.
- Instalacja pakietu tworzy działające polecenie `skills-admin`.
- Testy lokalne działają bez sieci; test sieciowy Git jest osobnym smoke testem.
- Zapis, recovery, uprawnienia plików i symlinki są sprawdzone na macOS i Linux;
  testy obejmują odmowę dostępu oraz kolizje nazw na systemie plików
  nierozróżniającym wielkości liter. Windows nie jest warunkiem wydania.
- Nie ma automatycznego przejmowania obcych katalogów ani utraty ręcznych zmian.

## Dalszy rozwój

### 0.2: organizacja i operacje zbiorcze

- Tagi są metadanymi menedżera i nie zmieniają `SKILL.md`.
- Preset jest nazwaną listą skilli z biblioteki, bez zakodowanych ścieżek maszyny.
- Zastosowanie presetu dodaje jego skille do jednego jawnego agenta i zakresu;
  nie usuwa innych wdrożeń. Zmiana presetu później nie synchronizuje celów.
- Plan zbiorczy sprawdza wszystkie konflikty przed zapisem i odmawia całości
  przy konflikcie. Odzyskiwanie obejmuje całą operację, nie losową część presetu.
- Polecenia `check --all` i `update --all` wymagają osobnego kontraktu wyników
  częściowych; nie są ukrytym wymaganiem MVP.

### 0.3: przenoszenie i backup

- Eksport i import ZIP skilli oraz manifestu źródeł z wersją schematu.
- Import archiwum chroni przed wyjściem poza katalog, symlinkami i bombami ZIP.
- Backup biblioteki obejmuje źródła, tagi i presety; wyklucza sekrety,
  absolutne ścieżki maszyny, blokady i transakcje w toku.
- Przywracanie najpierw planuje konflikty i zachowuje kopię aktualnego stanu.
- Przywrócenie nie odtwarza automatycznie wdrożeń do ścieżek innego komputera.

### Osobne decyzje po MVP

Marketplace wymaga stabilnego API, zasad cache i modelu identyfikacji źródeł.
Synchronizacja Git między urządzeniami wymaga osobnego modelu konfliktów
oraz rozdzielenia danych przenośnych od lokalnych ścieżek.
Marketplace i synchronizacja między komputerami nie blokują ukończenia 0.1.
