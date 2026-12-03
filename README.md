# Wohnungs-Alarm (kostenlos, Android)

Prüft alle 5 Minuten (06–23 Uhr) die Angebotsseiten in `sites.json` und schickt für jede NEUE Anzeige eine Push-Nachricht aufs Handy (App **ntfy**). Antippen öffnet die Anzeige.

## Einrichtung (ca. 10 Minuten)
1. Android: App **ntfy** aus dem Play Store installieren → „+“ → Topic abonnieren, z. B. `wohnung-asheesh-<zufallszahl>` (lang und zufällig wählen – wer den Namen kennt, kann mitlesen).
2. GitHub: neues **öffentliches** Repository anlegen (öffentlich = unbegrenzt kostenlose Actions-Minuten) und diese Dateien hochladen.
3. Repository → Settings → Secrets and variables → Actions → **New repository secret**: Name `NTFY_TOPIC`, Wert = dein Topic-Name.
4. Repository → Settings → Actions → General → Workflow permissions: **Read and write** aktivieren.
5. Tab **Actions** → „Wohnungs-Alarm“ → **Run workflow** (erster Lauf merkt sich nur die aktuellen Anzeigen, ohne Push). Ab dann kommt bei jeder neuen Anzeige eine Benachrichtigung.

## Überwachte Seiten
Wentzel Dr., Stark Immobilien, ohne-makler.net (Winterhude), Kleinanzeigen Hamburg (bis 1.400 €), Wohnwerte Hamburg, Bayer & Partner, Friedrichsen, Maike Schlöbohm, Baumgarte + Fiebig.
Bei Bayer, Friedrichsen und Baumgarte führt die Push-Nachricht auf die Angebotsliste (dort gibt es keine Einzel-Links).

## Weitere Seiten hinzufügen
In `sites.json` einen Eintrag ergänzen: Name, URL der Angebotsliste und ein `link_regex`, das die Links zu einzelnen Anzeigen erkennt. Im Actions-Log steht pro Seite, wie viele Anzeigen gefunden wurden – bei „0“ passt das Regex nicht.

## Hinweise
- GitHub-Zeitpläne laufen nicht sekundengenau, Verzögerungen von einigen Minuten sind normal.
- Es wird jede neue Anzeige gemeldet (auch Kauf/Gewerbe) – kurz prüfen, ob sie passt.
- ImmoScout24/Immowelt blockieren solche Abrufe; dafür die App-Alerts bzw. den Bewerbungsassistenten nutzen.
