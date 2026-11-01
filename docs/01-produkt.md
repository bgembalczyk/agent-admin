# Zakres produktu

Status: propozycja do implementacji. Wersja docelowa MVP: 0.1.
Wymagania oznaczone `F-*` są obowiązkowe w MVP.

## Cel

Użytkownik utrzymuje jedną bibliotekę skilli i świadomie wybiera,
które z nich udostępnia poszczególnym agentom, globalnie lub w projekcie.
CLI pokazuje rzeczywisty stan katalogów, pochodzenie plików oraz rozbieżności.
Nadaje się do codziennej pracy w terminalu i wywołań przez skrypty lub agentów.

Główny przebieg pracy:

1. Dodać skill z katalogu albo repozytorium Git do biblioteki.
2. Przeczytać instrukcje i sprawdzić pliki.
3. Wdrożyć wybrany skill do wskazanego agenta i zakresu.
4. Sprawdzić stan oraz różnice przed aktualizacją.
5. Zaktualizować bibliotekę, a następnie jawnie odświeżyć wdrożenia.

## Odniesienie do pierwowzoru

[README Skills Managera](https://github.com/xingkongliang/skills-manager#features)
opisuje centralną bibliotekę, wdrożenia do wielu agentów, projekty, presety,
tagi, aktualizacje i kopie Git. Poniższy podział jest naszą decyzją o kolejności
wdrożenia tych możliwości w CLI.

| Obszar | Wersja CLI |
| --- | --- |
| Biblioteka, lokalne źródła i Git | MVP |
| Wdrażanie globalne i projektowe przez symlinki | MVP |
| Podgląd, różnice, wykrywanie aktualizacji | MVP |
| Dowolne katalogi agentów | MVP |
| Interaktywna lista, podgląd i operacje z potwierdzeniem w TUI | MVP |
| Presety i tagi | 0.2 |
| Eksport, import archiwów i kopie biblioteki | 0.3 |
| Marketplace i synchronizacja między komputerami | Po MVP, osobna decyzja |
| Okna aplikacji, tray, motywy, autoupdater desktopowy | Poza produktem CLI |

## Wymagania MVP

| ID | Wymaganie |
| --- | --- |
| F-01 | Inicjalizacja oddzielnej biblioteki bez modyfikowania katalogów agentów. |
| F-02 | Instalacja jednego skilla z katalogu lokalnego albo wybranej ścieżki w repo Git. |
| F-03 | Lista, filtrowanie tekstowe, metadane i podgląd `SKILL.md`. |
| F-04 | Walidacja metadanych i bezpiecznej struktury plików przed zapisem. |
| F-05 | Wdrażanie i usuwanie wdrożeń do jawnie wybranego agenta oraz zakresu. |
| F-06 | Wdrażanie wyłącznie przez symlinki, odczyt starych kopii i ich bezpieczna konwersja. |
| F-07 | Stan rzeczywistych plików: także obcych, zmienionych i brakujących. |
| F-08 | Różnice biblioteka–źródło i biblioteka–wdrożenie. |
| F-09 | Sprawdzenie i aktualizacja źródła z ochroną lokalnych zmian. |
| F-10 | Import istniejącego skilla od agenta bez przejęcia jego katalogu. |
| F-11 | Podgląd zmian `--dry-run`, wynik JSON i stabilne kody zakończenia. |
| F-12 | Blokada równoległych zapisów, odzyskanie przerwanej operacji i diagnostyka. |
| F-13 | TUI w terminalu, obok nieinteraktywnych komend i JSON, korzystające z tych samych operacji. |
| F-14 | Profile Codex, Claude Code, Antigravity, OpenCode, Gemini CLI, Cursor, Goose i GitHub Copilot oraz wykrywanie bez nadpisywania istniejącej konfiguracji. |
| F-15 | Pierwszy start wybiera agenty i politykę auto-add, następnie konkretne wystąpienia skilli, pokazując duplikaty oraz konflikty wersji. |

## Zasady użytkowe

- `install` zmienia wyłącznie bibliotekę; `deploy` zmienia katalog agenta.
- Agent i zakres operacji zmieniającej wdrożenie muszą być jawne.
- Obecność katalogu agenta nie jest dowodem instalacji jego programu.
- Nie uruchamiamy instrukcji, skryptów, hooków ani instalatorów dostarczonych w skillu.
- Obcy katalog nigdy nie jest nadpisywany ani usuwany przez wdrożenie.
- Nowe wdrożenia nie są kopiami; linki od razu udostępniają zmiany biblioteki.
- Symlink daje agentowi dostęp do aktualnej biblioteki, także po jej zmianie.
- Nie deklarujemy, że agent już przeładował skill. Raportujemy stan plików;
  wymagane odświeżenie zależy od agenta.

## Zakres techniczny

Python 3.12+, macOS i Linux. Brak uprawnień do symlinka powoduje czytelny
błąd, bez niejawnej zmiany metody. Git jest wymagany wyłącznie dla źródeł Git.
Praca lokalna i odczyt stanu nie wymagają sieci ani konta użytkownika.
Windows pozostaje poza zakresem MVP; nie projektujemy pod niego adapterów
systemowych ani testów zgodności.

MVP nie zawiera serwera, demona, telemetrii, resolvera zależności skilli,
instalowania pakietów systemowych ani synchronizacji katalogów w tle.

## Założenia skali

Projektujemy pod jednego użytkownika, do 1000 skilli i kilkanaście agentów.
Pełny odczyt plików na potrzeby kontroli zmian jest akceptowalny w MVP.
Nie wprowadzamy indeksu wyszukiwarki ani bazy danych bez pomiarów,
które pokażą potrzebę.

Specyfikacja nie kopiuje kodu ani zasobów projektu referencyjnego.
Dystrybucja i licencja naszego pakietu wymagają wyboru przy pierwszym wydaniu.
