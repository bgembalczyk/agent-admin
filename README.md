# skills-admin

Specyfikacja samodzielnego CLI w Pythonie do zarządzania skillami agentów AI.
Nazwa pakietu i polecenia: `skills-admin`. Wymagany Python: 3.12+,
zgodnie z istniejącym `pyproject.toml`.
Platformy MVP: macOS i Linux.

## Dokumenty

| Plik | Zawartość |
| --- | --- |
| [Zakres produktu](docs/01-produkt.md) | Cele, inspiracja, wymagania i granice MVP |
| [Kontrakt CLI](docs/02-cli.md) | Polecenia, przykłady, JSON i błędy |
| [Architektura i dane](docs/03-architektura.md) | Biblioteka, źródła, wdrożenia i bezpieczeństwo zapisu |
| [Plan i odbiór](docs/04-plan-i-odbior.md) | Etapy implementacji oraz sprawdzalne scenariusze |

Dokumenty opisują planowany produkt, a nie działającą implementację.
Przykłady poleceń są kontraktem do wdrożenia. Stan specyfikacji: 2026-11-01.

## Założenia

Pierwsza wersja obsługuje lokalne katalogi, repozytoria Git, Codex,
Claude Code oraz własne ścieżki agentów. Instalacja do biblioteki
i udostępnienie agentowi to oddzielne operacje. Domyślną metodą
udostępnienia jest kopia; symlink wymaga jawnego wyboru.

Zakres i decyzje techniczne są propozycją dla tego repozytorium.
Nie zakładamy kompatybilności z bazą ani konfiguracją Skills Managera.

## Inspiracja i źródła

[Skills Manager](https://github.com/xingkongliang/skills-manager) jest punktem
odniesienia funkcjonalnego. Jego README opisuje także istniejący CLI w Rust;
celem tutaj jest samodzielny pakiet Pythonowy.

Format wejściowy określa [Agent Skills](https://agentskills.io/specification).
Ścieżki agentów należy traktować jako osobną, wersjonowaną konfigurację,
ponieważ różne narzędzia mogą zmieniać zasady wykrywania skilli.
