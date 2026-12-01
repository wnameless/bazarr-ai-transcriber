# bazarr-ai-transcriber

[English](README.md) | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | **Deutsch** | [Français](README.fr.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md)

> Maßgeblich ist die englische [README.md](README.md); diese Übersetzung kann hinterherhinken.

Untertitel für die Videos, die niemand untertitelt hat.

Manche Serien und Filme bekommen nie Untertitel – ältere Fernsehproduktionen, kleine Veröffentlichungen,
alles in einer Sprache, die die Untertitel-Seiten nicht abdecken. Bazarr findet nichts, und das Element
bleibt für immer „fehlend“. Dieser Dienst hört sich den Ton auf der eigenen GPU an (Whisper, ca. 17× Echtzeit
auf einem M4 Mac), schreibt Untertitel in der gesprochenen Sprache und kann sie anschließend in die Sprache
übersetzen, in der tatsächlich geschaut wird.

- **Nirgends ein Untertitel?** Der Ton wird lokal transkribiert; er verlässt den eigenen Rechner nie.
- **Lieber in der eigenen Sprache?** Übersetzt wird mit einem LLM-Konto, das ohnehin schon vorhanden ist
  (die Kommandozeilen-Tools von Gemini, Claude oder ChatGPT oder eine beliebige OpenAI-kompatible API),
  wobei Namen über eine ganze Serie hinweg einheitlich bleiben.
- **Läuft von selbst.** Ein nächtlicher Auftrag ergänzt nach einigen Tagen, was dann noch fehlt. So bekommen
  menschliche Untertitel immer zuerst die Chance und ersetzen die KI-Untertitel, sobald sie auftauchen.

Der Dienst wird in [Bazarr](https://www.bazarr.media/) als Whisper-Provider und Übersetzer eingebunden;
Bazarr bleibt der Untertitel-Manager. *Inoffiziell – steht in keiner Verbindung zum Bazarr-Projekt.*

## Funktionsweise

Der Dienst verwaltet **keine** Untertitel selbst. Bazarr bleibt der einzige Untertitel-Manager (wann gesucht
wird, Dateinamen, Verlauf, Upgrades); dieser Dienst beantwortet zwei APIs, die Bazarr bereits spricht, dazu
kommt ein optionaler nächtlicher Auftrag, der Bazarrs eigene Schaltflächen betätigt:

| Bazarr-Einstellung | Hier bereitgestellte API | Was sie tut |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice: `POST /asr`, `POST /detect-language` | Sprache → SRT in der Originalsprache (Whisper large-v3-turbo), neu in gut lesbare Untertitel segmentiert, Halluzinationen entfernt |
| Subtitles → Translating → **Lingarr** | Lingarr: `POST /api/translate/content` | Übersetzt einen Untertitel mit einem LLM, in Blöcken mit Glossar, Namen pro Serie gemerkt und mit einer Prüfung, dass jede Zeile synchron bleibt |
| — | nächtlicher Lückenfüller | Für Elemente, denen die eigene Sprache nach N Tagen noch fehlt: Bazarr einen vorhandenen Untertitel übersetzen lassen oder zuerst eine Whisper-Transkription holen lassen |

Bazarr „lädt“ den Whisper-Untertitel wie jedes Provider-Ergebnis herunter, mit einer festen niedrigen
Bewertung. Dadurch gewinnen menschliche Untertitel immer und ersetzen ihn, sobald sie auftauchen. Wegen
dieser niedrigen Bewertung wählt Bazarr ihn aber auch nie von sich aus; erst der nächtliche Lückenfüller
macht aus „fehlend“ ein „untertitelt“.

## Plattformen

Die Transkription nutzt standardmäßig [whisper.cpp](https://github.com/ggml-org/whisper.cpp): eine Engine
für jede GPU, über das Backend, mit dem das jeweilige `whisper-cli` gebaut wurde. Auf einem M4 Mac (Metal)
dauert eine 46-minütige Folge ca. 2,5 Minuten (17× Echtzeit). Das Modell (`large-v3-turbo`, 1,6 GB) wird
bei der ersten Verwendung heruntergeladen.

| | Whisper | Bezugsquelle |
|---|---|---|
| macOS (Apple Silicon) | whisper.cpp, Metal | `brew install whisper-cpp` |
| Linux, NVIDIA- / AMD- / Intel-GPU | whisper.cpp, gebaut mit CUDA / ROCm oder Vulkan / Vulkan | Paket der Distribution oder selbst bauen (Installer *in Arbeit*) |
| Linux, NVIDIA ohne Kompilieren | faster-whisper | `pip`-Extra `[cuda]` (bringt die CUDA-Bibliotheken mit; nur der Treiber wird benötigt) |
| Nur CPU | beide | langsamer |
| Docker (Linux) | faster-whisper (CPU / NVIDIA) oder whisper.cpp (CPU / Vulkan) | Community-Beispiel in [`examples/docker`](examples/docker) |

Die NVIDIA-/AMD-/Intel-Varianten sind nach Spezifikation geschrieben, aber noch nicht auf echter Hardware
getestet – Rückmeldungen sind willkommen.

## Installation

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

`install.sh` funktioniert unter macOS und Linux, installiert bei Bedarf [uv](https://docs.astral.sh/uv/)
und startet den Dienst im Hintergrund: als launchd-Agent unter macOS (startet bei der Anmeldung), als
systemd-Benutzerdienst unter Linux (mit Linger, sodass er beim Booten startet, ohne dass sich jemand
anmeldet). Durch erneutes Ausführen wird aktualisiert oder werden Antworten geändert; die Konfigurationsdatei
wird nie überschrieben.

Auswahl der Whisper-Engine (der Installer erkennt die GPU und schlägt eine vor):

| `--whisper` | für | Hinweise |
|---|---|---|
| `whisper.cpp` | macOS (Metal) oder jeder Rechner, auf dem `whisper-cli` schon vorhanden ist | macOS: bietet `brew install whisper-cpp` an |
| `faster-whisper-cuda` | Linux + NVIDIA | nur pip, braucht lediglich den NVIDIA-Treiber |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD oder Intel / AMD ROCm | kompiliert whisper.cpp nach `~/.local/bin` ([`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)) |
| `faster-whisper` | nur CPU | ca. 3× Echtzeit auf 9 CPU-Kernen; whisper.cpp auf der CPU kam auf ca. 1,4× |
| `skip` | nur Übersetzung | |

Danach <http://127.0.0.1:6769/> öffnen: Bei einer frischen Installation öffnet sich der Assistent
**Einrichtung** von selbst.

1. **Bazarr**: URL + API key, direkt getestet (der Key landet in einer Datei mit chmod 600, nicht in der
   Konfiguration).
2. **Whisper**: prüft `whisper-cli`, lädt das Modell mit Fortschrittsanzeige herunter, macht einen Testlauf
   und zeigt, welches Backend tatsächlich verwendet wird (z. B. „Apple GPU (Metal)“, „NVIDIA GPU (CUDA)“
   oder eine CPU-Warnung).
3. **Übersetzungs-Engine**: agy / claude / codex / eine OpenAI-kompatible API wählen und zwei Testzeilen
   übersetzen. Das prüft Anmeldung, Modellname und Kontingent in einem Schritt.
4. **Bazarr hierher verweisen**: ermittelt die URL, die Bazarr verwenden soll (`host.docker.internal` aus
   einem Docker-Desktop- / OrbStack-Container, die Docker-Bridge unter Linux, die LAN-/VPN-Adresse, wenn
   Bazarr auf einem anderen Rechner läuft; niemals eine öffentliche Adresse), aktiviert in Bazarr den
   Whisper-Provider und den Lingarr-Übersetzer mit dieser URL und legt Zielsprache und nächtlichen Zeitplan
   fest. Muss dieser Dienst über localhost hinaus lauschen, kann er umstellen, ein Token erzeugen und sich
   selbst neu starten.

Der Dienst lauscht auf Port 6769 (neben Bazarrs 6767). Bazarrs Whisper-Provider schlägt `http://127.0.0.1:9000` vor, den Port des älteren whisper-asr-webservice; der letzte Schritt des Einrichtungsassistenten trägt die richtige Adresse für dich ein.

## Updates

Der Dienst prüft alle 12 Stunden die **GitHub Releases** dieses Repositorys (`update.check`; nur getaggte
Releases, nie der neueste Stand des Branches) und zeigt neue Versionen samt Release Notes in der Web-UI an.
Bei einer mit `install.sh` installierten Kopie, deren git-Checkout keine lokalen Änderungen hat, enthält
der Hinweis eine Schaltfläche **Aktualisieren**: Sie checkt das Release-Tag aus, führt `./install.sh --yes`
erneut aus (mit denselben Antworten wie zuvor), wartet, bis der Dienst mit der neuen Version wieder läuft,
und **setzt** auf den vorherigen Checkout **zurück**, falls nicht. Fortschritt und Log liegen im
Datenordner (`update.json`, `update.json.log`).

Von Hand: `git fetch --tags && git checkout <tag> && ./install.sh --yes`.
Docker- oder andere Installationen bekommen nur den Hinweis; sie werden so aktualisiert, wie sie installiert
wurden.

## Web-UI und Konfiguration

<http://127.0.0.1:6769/> – laufende Aufträge mit Fortschritt, Status von Engine und Ausweichstufen, die
nächtliche Warteschlange (Jetzt ausführen / Pausieren / Jetzt verarbeiten / Überspringen), Verlauf und ein
Tab **Einstellungen**.

Maßgeblich ist die Konfigurationsdatei (`~/.config/bazarr-ai-transcriber/config.yaml`, siehe
[`config.example.yaml`](config.example.yaml)). Der Tab „Einstellungen“ bearbeitet genau diese Datei an Ort
und Stelle und behält ihre Kommentare bei, sodass Bearbeiten von Hand weiterhin funktioniert; ein Speichern
auf Basis einer veralteten Fassung der Datei wird abgelehnt, statt sie zu überschreiben. Gespeicherte
Änderungen gelten ohne Neustart (außer `server.*`).

Jede Einstellung lässt sich auch per Umgebungsvariable setzen – `BAT_HOST`, `BAT_PORT`, `BAT_TOKEN`,
`BAT_DATA_DIR`, `BAT_CONFIG` oder `BAT__<section>__<key>=<yaml>` für alles andere
(`BAT__translate__engine=openai`). Diese haben Vorrang vor der Datei und erscheinen in der UI als gesperrt.

Die UI gibt es auf English, 繁體中文, 简体中文, Deutsch, Français, Español und Português (Brasil); sie folgt
der Sprache des Browsers und lässt sich im Kopfbereich umschalten. Die Texte liegen in
[`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n), eine JSON-Datei pro Sprache mit `en.json` als
Quelle. Für eine neue Sprache `en.json` nach `<code>.json` kopieren (ein BCP-47-Tag), die Werte übersetzen
und `_meta.name` / `_meta.locale` setzen; weggelassene Schlüssel fallen auf Englisch zurück. Die
Sprachnamen kommen vom Browser (`Intl.DisplayNames`).

## Sicherheit

- Lauscht standardmäßig auf `127.0.0.1`. Der Dienst führt KI-Tools unter dem eigenen Benutzerkonto aus,
  daher nicht im Internet erreichbar machen.
- Wird er an eine LAN- / Docker-Bridge-Adresse gebunden, `server.token` setzen: Die Web-UI fragt einmalig
  danach, und Bazarr sendet es über das Lingarr-Feld „API key“.
- Bazarrs Whisper-Provider kann kein Token senden, daher ist `/asr` nur durch `server.allow` geschützt
  (standardmäßig private Adressbereiche).

## Übersetzungs-Engines

| Engine | Authentifizierung | Modelleinstellung | Hinweise |
|---|---|---|---|
| `agy` | Anmeldung in der Antigravity CLI | Glob über `agy models`, z. B. `gemini-[0-9]*-hydrogen` + `effort: medium` | löscht die Unterhaltungen, die es anlegt |
| `claude` | Anmeldung in Claude Code | `sonnet` / `opus` / `haiku` | `--no-session-persistence`, keine Tools |
| `codex` | Anmeldung in der Codex CLI | Glob über `codex debug models` | `--ephemeral`, schreibgeschützte Sandbox |
| `openai` | API key (Datei oder Umgebungsvariable) | jede ID aus `/v1/models` | OpenAI, DeepSeek, Gemini API, OpenRouter, Ollama, LiteLLM |

- Globs werden zur neuesten passenden Version aufgelöst. Eine Ziffer festlegen (`gemini-[0-9]*-neon`, nicht
  `gemini-*-neon`), damit keine fremden Modelle getroffen werden.
- `quota_fallback` wechselt zu günstigeren Engines, wenn bei einer das Kontingent aufgebraucht ist, mit
  einer Abkühlzeit.
- Abo-CLIs werden ausschließlich über ihre offiziellen Headless-Modi angesteuert. Ob die Nutzung per Skript
  zum eigenen Tarif passt, ist eine Sache zwischen dir und dem Anbieter – bitte deren Bedingungen prüfen.

Untertitel werden in nummerierten Blöcken gesendet (standardmäßig 80 Untertitel) zusammen mit einem
Namensglossar, das einmal pro Datei erstellt wird. Die für eine Folge gewählten Namen werden für die Serie
gemerkt (`series-glossary.json` im Datenordner, bearbeitbar) und in den nächsten Folgen wiederverwendet.
Jede übersetzte Zeile wiederholt außerdem die ersten Wörter ihrer Ausgangszeile. So wird ein Block, in dem
das Modell Sätze über Untertitelgrenzen hinweg neu verteilt hat (jeder Untertitel eine Zeile zu spät, was
eine ID-Prüfung nicht erkennt), neu übersetzt. Größere Blöcke sind schneller, machen dieses Neuverteilen
aber wahrscheinlicher.

- `codex` nutzt standardmäßig die Stufe `luna`, die mit einem kostenlosen ChatGPT-Konto funktioniert.
- Die Zeilenprüfung ist standardmäßig nur für die `openai`-Engine an (`check_alignment: auto`): Zeilen verschieben vor allem lokale und kleine Modelle, und die Prüfung kostet etwa 30 % mehr Übersetzungszeit. Mit `on` oder `off` lässt sie sich erzwingen.
- Lokale OpenAI-kompatible Server: Wenn ein kleines Modell die Vorlage kopiert oder seine Antwort mit
  Leerzeichen auffüllt, `json_mode: object` setzen; bei Thinking-Modellen zusätzlich `effort: none`.

## Lizenz

MIT
