# Apple Music Unified

Container Docker multi-arch (**ARM64 + AMD64**) che scarica musica da Apple Music in **ALAC / Hi-Res Lossless** tramite una **interfaccia web**, con **conversione on-demand in FLAC o MP3**.

Nessuna emulazione QEMU, né in build né a runtime. Tutto gira **nativo** sulla tua architettura: ARM64 (Raspberry Pi 4/5, Apple Silicon, server ARM, OMV) oppure AMD64 (Intel, AMD, PC desktop, NAS x86). La CI builda su runner nativi per entrambe le architetture.

---

## Caratteristiche

- 🍎 **Download Apple Music** in ALAC e Hi-Res 24/192 (sempre lossless nativo, nessuna conversione automatica)
- 🌐 **Web UI integrata** (porta 8080): incolla URL, scegli qualità, guarda il progresso in tempo reale
- 🎯 **Supporto artisti**: risolve la discografia e permette di selezionare quali album scaricare
- 💾 **Organizzazione automatica**: `Artista/Album/NN. Titolo.m4a` con copertina e tag completi
- 🎼 **Conversione on-demand**: pulsante dedicato "Converti ALAC" → scegli tu **se, quando e come** convertire (FLAC o MP3 320k)
- ⚡ **Multi-arch nativo**: build CI su runner nativi ARM64 e AMD64, nessuna emulazione
- 📦 **Single container**: wrapper + downloader + web UI in un'unica immagine
- 🔐 **Setup guidato da browser**: al primo avvio un wizard chiede email, password, 2FA e token
- 💿 **Persistenza dei token**: dopo il primo login, i riavvii non richiedono più credenziali
- 🐳 **Deploy con un compose**: pronto per Portainer, OMV, qualsiasi host Docker

---

## Stack tecnico

| Componente | Descrizione |
| --- | --- |
| **Wrapper** | WorldObservationLog/wrapper compilato da sorgente per ARM64 e AMD64 |
| **Downloader** | apmyx (Go, backend nativo multi-arch, pinnato al tag **v1.0.2**) |
| **Web UI** | Flask + JavaScript |
| **Post-processing** | FFmpeg (conversione FLAC/MP3) + MP4Box (GPAC via Homebrew) |
| **Build** | GitHub Actions: job paralleli su runner nativi (ARM64 + AMD64), cache per architettura, merge dei manifest |

> **Nota sul pin apmyx**: da ottobre 2026 il repository upstream `rwnk-12/apmyx-gui` è passato a un backend Python. Il tag `v1.0.2` (commit `5896d6f`, luglio 2026) è l'ultima versione con backend Go compatibile con questa immagine. **Non rimuovere il pin nel Dockerfile.**

---

## Requisiti

- Docker con supporto multi-arch (Docker 20+, BuildKit)
- Host ARM64 o AMD64 (Raspberry Pi 4/5, Apple Silicon, VPS ARM, Intel/AMD)
- Abbonamento Apple Music attivo
- Almeno 3 GB di spazio per l'immagine

---

## Deploy

### docker-compose.yml

```yaml
services:
  apple-music:
    image: ghcr.io/ciux23/apple-music-unified:latest
    container_name: apple-music
    restart: unless-stopped

    privileged: true
    security_opt:
      - seccomp:unconfined
      - apparmor:unconfined

    ports:
      - "8080:8080"

    environment:
      - PUID=1000
      - PGID=1000

    volumes:
      - ./wrapper-data:/app/rootfs/data
      - /percorso/musica:/downloads
```

### Avvio

```bash
docker compose up -d
```

Poi apri `http://IP_DEL_SERVER:8080` nel browser.

---

## Primo avvio — Setup Wizard

Al primo avvio il container mostra un **wizard nel browser** in tre step:

### Step 1 — Email e password Apple ID

Inserisci le credenziali del tuo account Apple Music. Vengono usate **solo** per il login iniziale e non vengono salvate.

### Step 2 — Codice 2FA

Apple invia un codice a 6 cifre sui tuoi dispositivi. Inseriscilo nel campo che appare nel wizard. **Hai 90 secondi** per farlo.

### Step 3 — Token apmyx (media-user-token)

Incolla il tuo `media-user-token`, che trovi nei cookie di Apple Music:

1. Apri music.apple.com nel browser (già loggato)
2. Apri DevTools (F12 o Cmd+Opt+I)
3. Vai su **Application → Cookies → music.apple.com**
4. Cerca il cookie `media-user-token`
5. Copia il valore (inizia con `0.Ajsn7...`) e incollalo nel wizard

Al termine, il container parte in modalità servizio e i token vengono salvati in `wrapper-data/`. Ai riavvii successivi **non verranno più chieste le credenziali**.

---

## Uso

Il flusso è diviso in due momenti distinti: **download** e **conversione**.

### Download

- **Incolla un URL Apple Music** (brano, album, playlist o artista)
- **Scegli la qualità**: Hi-Res 24/192 oppure Lossless
- **Per gli artisti**: seleziona dalla lista quali album scaricare
- **Vedi il progresso** in tempo reale con barra e log completo

Il download produce **sempre e solo file ALAC** (`.m4a`) in `/downloads/ALAC/Artista/Album/`. Nessuna conversione automatica, mai.

### Conversione (on-demand)

Quando vuoi, scegli il formato dal menu **"Converti in"** e premi **"Converti ALAC"**:

- Converte **tutto** ciò che si trova in `/downloads/ALAC` (non solo l'ultimo download)
- Destinazione: `/downloads/FLAC/...` oppure `/downloads/MP3/...`, stessa struttura `Artista/Album`
- Barra di progresso per file
- Al termine, **se non ci sono errori**, la cartella `/downloads/ALAC` viene eliminata (è solo un volano). Se anche un solo file fallisce, la cartella e i sorgenti restano intatti per un nuovo tentativo

### Formati di output

| Formato | Descrizione |
| --- | --- |
| **ALAC** | File `.m4a` nativo (default Apple Music), cartella `/downloads/ALAC` |
| **FLAC** | Conversione lossless con `ffmpeg`: frequenza nativa preservata, copertina ridimensionata a 1400×1400, tag e testi preservati |
| **MP3** | Conversione con `ffmpeg` (libmp3lame): **320 kbps CBR, 44.1 kHz**, tag ID3v2.3 e copertina. Nota: i testi LRC embedded non sono garantiti nel passaggio a MP3 (limite del muxer ffmpeg); tag standard e copertina sì |

I file vengono salvati con permessi `1000:1000` (o i valori `PUID`/`PGID` configurati).

---

## Modalità d'uso

Il wrapper di decrittografia mantiene una sessione con Apple che, dopo diversi giorni di attività continua, può scadere e causare errori di playback. Per questo sono consigliate due modalità d'uso.

### Modalità 1 — On-demand (consigliata)

Avvii il container solo quando devi scaricare qualcosa, poi lo fermi.

**Vantaggi:**

- Zero consumo di risorse quando spento
- Nessun rischio di sessione scaduta (il wrapper non resta mai attivo a lungo)
- Nessuna configurazione aggiuntiva

**Flusso:**

1. Nella UI di OMV: **Services → Compose → apple-music → Up** (o `sudo docker start apple-music`)
2. Attendi 20-30 secondi che il wrapper faccia login e vada in ascolto
3. Apri la Web UI, scarica quello che ti serve
4. Quando hai finito: **Services → Compose → apple-music → Down** (o `sudo docker stop apple-music`)

### Modalità 2 — Always-on con autoheal

Se vuoi il container sempre attivo, serve un sistema che lo riavvii quando la sessione del wrapper scade.

**docker-compose.yml** (estratto delle parti rilevanti):

```yaml
services:
  apple-music:
    image: ghcr.io/ciux23/apple-music-unified:latest
    container_name: apple-music
    restart: unless-stopped
    privileged: true
    security_opt:
      - seccomp:unconfined
      - apparmor:unconfined
    labels:
      - autoheal=true
    healthcheck:
      test: ["CMD-SHELL", "curl -f http://localhost:8080/ || exit 1"]
      interval: 60s
      timeout: 10s
      retries: 3
      start_period: 60s
    ports:
      - "8080:8080"
    environment:
      - PUID=1000
      - PGID=1000
    volumes:
      - ./wrapper-data:/app/rootfs/data
      - /percorso/musica:/downloads

  autoheal:
    image: willfarrell/autoheal:latest
    container_name: autoheal
    restart: always
    environment:
      - AUTOHEAL_CONTAINER_LABEL=all
      - AUTOHEAL_INTERVAL=30
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
```

**Come funziona:** ogni 60 secondi Docker verifica che la Web UI risponda. Dopo 3 fallimenti consecutivi il container viene marcato `unhealthy`. `autoheal` lo rileva e lo riavvia automaticamente, ripristinando la sessione del wrapper.

**Alternativa senza autoheal:** un cron job sul host che riavvii il container ogni 24 ore.

```
0 4 * * * /usr/bin/docker restart apple-music
```

### Quale scegliere

| Modalità | Quando usarla | Complessità |
| --- | --- | --- |
| **On-demand** | Uso manuale, scarichi occasionali | Bassa |
| **Always-on + autoheal** | Download automatici, uso frequente | Alta |
| **Always-on + cron restart** | Always-on ma senza container extra | Media |

---

## Aggiornamenti

L'immagine viene **buildata automaticamente** ad ogni push su `main` tramite GitHub Actions, su runner nativi per ARM64 e AMD64 (nessuna emulazione).

### Con watchtower

Se hai watchtower attivo sull'host:

```yaml
services:
  watchtower:
    image: nickfedor/watchtower:latest
    restart: unless-stopped
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
    environment:
      - WATCHTOWER_CLEANUP=true
      - WATCHTOWER_POLL_INTERVAL=86400
```

Oppure forza un aggiornamento immediato:

```bash
docker exec -it watchtower /watchtower --run-once apple-music
```

### Manuale (via UI OMV)

1. **Services → Compose → Files → apple-music → Pull** (scarica l'immagine nuova)
2. **Services → Compose → Files → apple-music → Up** (ricrea il container)

### Manuale (riga di comando)

```bash
docker compose pull && docker compose up -d
```

---

## Note legali e disclaimer

Questo progetto scarica contenuti protetti da DRM. Funziona **solo** con un abbonamento Apple Music attivo e per **uso personale**.

**Scopo didattico.** Il codice è fornito esclusivamente a scopo educativo e di studio, per comprendere il funzionamento dei sistemi DRM, dei wrapper di decrittografia e delle architetture Docker multi-stage. Non è inteso come strumento per la pirateria o la distribuzione illecita di contenuti.

**Nessuna responsabilità.** L'autore non si assume alcuna responsabilità per:

- Uso improprio, illegale o non autorizzato del software
- Violazioni di termini di servizio, copyright o leggi locali da parte degli utenti
- Danni diretti o indiretti derivanti dall'utilizzo del codice
- Eventuali conseguenze sul proprio account Apple Music

**Responsabilità dell'utente.** Chi utilizza questo progetto è l'unico responsabile del rispetto delle leggi vigenti nel proprio paese, dei termini di servizio di Apple e dei diritti d'autore. Se non sei sicuro della legalità del suo utilizzo nella tua giurisdizione, **non usarlo**.

**Nessuna ridistribuzione.** I contenuti scaricati **non devono** essere condivisi, ridistribuiti, venduti o pubblicati in alcuna forma. Questo software è pensato per uso strettamente privato.

**Nessuna affiliazione.** Questo progetto non è affiliato, approvato o sponsorizzato da Apple Inc., da WorldObservationLog, da itouakirai o da rwnk-12. Tutti i marchi citati appartengono ai rispettivi proprietari.

**Licenza MIT.** Il codice è rilasciato sotto licenza MIT. Vedi il file LICENSE per i dettagli.

---

## Crediti

- WorldObservationLog/wrapper — wrapper FPS per la decrittografia
- itouakirai/wrapper — fork con adattamenti ARM64 (per il binario main ARM64)
- rwnk-12/apmyx-gui — downloader apmyx
- glomatico/gamdl — ispirazione per la struttura di configurazione
