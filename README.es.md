# bazarr-ai-transcriber

[English](README.md) | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | **Español** | [Português (Brasil)](README.pt-BR.md)

> La versión en inglés [README.md](README.md) es la de referencia; esta traducción puede ir con retraso.

Subtítulos para los videos que nadie subtituló.

Algunas series y películas nunca reciben subtítulos: televisión antigua, lanzamientos pequeños,
cualquier cosa en un idioma que los sitios de subtítulos no cubren. Bazarr no encuentra nada y el
elemento queda como "faltante" para siempre. Este servicio escucha el audio en tu propia GPU
(Whisper, ~17× tiempo real en un Mac M4), escribe subtítulos en el idioma hablado y luego puede
traducirlos al idioma en el que realmente ves las cosas.

- **¿No hay subtítulos en ningún sitio?** Transcribe el audio localmente; el audio nunca sale de tu equipo.
- **¿Los quieres en tu idioma?** Traduce con una cuenta de LLM que ya tienes
  (las herramientas de línea de comandos de Gemini, Claude o ChatGPT, o cualquier API compatible con OpenAI),
  manteniendo los nombres coherentes en toda una serie.
- **Sin intervención.** Un trabajo nocturno completa lo que sigue faltando después de unos días, así que
  los subtítulos hechos por personas siempre tienen la primera oportunidad y reemplazan a los de IA cuando aparecen.

Se conecta a [Bazarr](https://www.bazarr.media/) como su proveedor Whisper y su traductor;
Bazarr sigue siendo tu gestor de subtítulos. *No oficial: sin relación con el proyecto Bazarr.*

## Cómo funciona

**No** gestiona subtítulos por su cuenta. Bazarr sigue siendo el único gestor de subtítulos (cuándo
buscar, nombres de archivo, historial, mejoras); este servicio responde a dos API que Bazarr ya usa,
más un trabajo nocturno opcional que pulsa los propios botones de Bazarr por ti:

| Ajuste de Bazarr | API que se sirve aquí | Qué hace |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice: `POST /asr`, `POST /detect-language` | Voz → SRT en el idioma original (Whisper large-v3-turbo), re-segmentado en subtítulos legibles y sin alucinaciones |
| Subtitles → Translating → **Lingarr** | Lingarr: `POST /api/translate/content` | Traduce un subtítulo con un LLM, por lotes y con un glosario, recordando los nombres por serie y comprobando que cada línea siga en su sitio |
| — | relleno nocturno | Para los elementos a los que todavía les falta tu idioma después de N días: pide a Bazarr que traduzca un subtítulo existente, o que primero descargue una transcripción de Whisper |

Bazarr "descarga" el subtítulo de Whisper como cualquier resultado de un proveedor, con una puntuación
fija y baja, así que los subtítulos hechos por personas siempre ganan y lo reemplazan cuando aparecen.
Esa puntuación baja es también la razón por la que Bazarr nunca lo elige por sí solo; el relleno nocturno
es lo que convierte "faltante" en "subtitulado".

## Plataformas

La transcripción usa [whisper.cpp](https://github.com/ggml-org/whisper.cpp) de forma predeterminada: un
solo motor para cualquier GPU, a través del backend con el que se haya compilado tu `whisper-cli`. En un
Mac M4 (Metal), un episodio de 46 minutos tarda ~2,5 minutos (17× tiempo real). El modelo
(`large-v3-turbo`, 1,6 GB) se descarga la primera vez que se usa.

| | Whisper | Cómo obtenerlo |
|---|---|---|
| macOS (Apple Silicon) | whisper.cpp, Metal | `brew install whisper-cpp` |
| Linux, GPU NVIDIA / AMD / Intel | whisper.cpp compilado con CUDA / ROCm o Vulkan / Vulkan | el paquete de tu distribución, o compilarlo (instalador *en desarrollo*) |
| Linux, NVIDIA sin compilar | faster-whisper | extra de `pip` `[cuda]` (trae las bibliotecas de CUDA; solo hace falta el driver) |
| Solo CPU | cualquiera de los dos | más lento |
| Docker (Linux) | faster-whisper (CPU / NVIDIA) o whisper.cpp (CPU / Vulkan) | ejemplo de la comunidad en [`examples/docker`](examples/docker) |

Las rutas para NVIDIA/AMD/Intel están escritas según la especificación, pero todavía no se han probado
en hardware real; cualquier informe es bienvenido.

## Instalación

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

`install.sh` funciona en macOS y Linux, instala [uv](https://docs.astral.sh/uv/) si hace falta y
ejecuta el servicio en segundo plano: un agente de launchd en macOS (arranca al iniciar sesión) y un
servicio de usuario de systemd en Linux (con linger, para que arranque con el sistema sin que nadie
inicie sesión). Volver a ejecutarlo es la forma de actualizar o cambiar las respuestas; el archivo de
configuración nunca se sobrescribe.

Opciones de motor de Whisper (el instalador detecta la GPU y sugiere una):

| `--whisper` | para | notas |
|---|---|---|
| `whisper.cpp` | macOS (Metal), o cualquier equipo que ya tenga `whisper-cli` | macOS: ofrece `brew install whisper-cpp` |
| `faster-whisper-cuda` | Linux + NVIDIA | solo pip, solo necesita el driver de NVIDIA |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD o Intel / AMD ROCm | compila whisper.cpp en `~/.local/bin` ([`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)) |
| `faster-whisper` | solo CPU | ~3× tiempo real con 9 núcleos de CPU; whisper.cpp en la CPU dio ~1,4× |
| `skip` | solo traducción | |

Después abre <http://127.0.0.1:6769/>: en una instalación nueva, el asistente de **Configuración inicial** se abre solo.

1. **Bazarr**: URL + clave API, probadas en el momento (la clave se guarda en un archivo con chmod 600, no en la configuración).
2. **Whisper**: comprueba `whisper-cli`, descarga el modelo mostrando el progreso, hace una prueba y
   muestra qué backend usa realmente (por ejemplo, "Apple GPU (Metal)", "NVIDIA GPU (CUDA)" o un aviso de CPU).
3. **Motor de traducción**: elige agy / claude / codex / una API compatible con OpenAI y traduce dos
   líneas de prueba, lo que comprueba de una vez el inicio de sesión, el nombre del modelo y la cuota.
4. **Conectar Bazarr a este servicio**: determina la URL que debe usar Bazarr (`host.docker.internal` desde
   un contenedor de Docker Desktop / OrbStack, el bridge de Docker en Linux, la dirección de la LAN/VPN
   cuando Bazarr está en otro equipo; nunca una dirección pública), activa el proveedor Whisper de Bazarr
   y su traductor Lingarr con esa URL, y define el idioma de destino y el horario nocturno. Si este
   servicio tiene que escuchar más allá de localhost, puede hacer el cambio, crear un token y reiniciarse solo.

El servicio escucha en el puerto 6769 (junto al 6767 de Bazarr). El proveedor Whisper de Bazarr sugiere `http://127.0.0.1:9000`, el puerto del antiguo whisper-asr-webservice; el último paso del asistente pone la dirección correcta por ti.

## Actualizaciones

El servicio consulta las **GitHub Releases** de este repositorio cada 12 horas (`update.check`; solo
versiones etiquetadas, nunca la punta de la rama) y muestra las nuevas en la interfaz web con sus notas.
En una copia instalada con `install.sh` cuyo checkout de git no tiene cambios locales, el aviso tiene un
botón de **Actualizar**: hace checkout de la etiqueta de la versión, vuelve a ejecutar `./install.sh --yes`
(con las mismas respuestas que antes), espera a que el servicio vuelva con la nueva versión y, si no
vuelve, **regresa** al checkout anterior. El progreso y el log están en la carpeta de datos
(`update.json`, `update.json.log`).

A mano: `git fetch --tags && git checkout <tag> && ./install.sh --yes`.
Las instalaciones con Docker u otros métodos solo reciben el aviso; actualízalas de la misma forma en que las instalaste.

## Interfaz web y configuración

<http://127.0.0.1:6769/>: trabajos en curso con su progreso, estado del motor y del respaldo, la cola
nocturna (Ejecutar ahora / Pausar / Procesar ahora / Omitir), el historial y una pestaña de **Ajustes**.

El archivo de configuración (`~/.config/bazarr-ai-transcriber/config.yaml`, ver
[`config.example.yaml`](config.example.yaml)) es la referencia. La pestaña Ajustes edita ese mismo
archivo en su lugar, conservando sus comentarios, así que editarlo a mano sigue funcionando; un
guardado basado en una copia desactualizada del archivo se rechaza en lugar de sobrescribirlo. Los
cambios guardados se aplican sin reiniciar (excepto `server.*`).

Cada ajuste también se puede definir con una variable de entorno: `BAT_HOST`, `BAT_PORT`, `BAT_TOKEN`,
`BAT_DATA_DIR`, `BAT_CONFIG`, o `BAT__<section>__<key>=<yaml>` para todo lo demás
(`BAT__translate__engine=openai`). Estas tienen prioridad sobre el archivo y aparecen bloqueadas en la interfaz.

La interfaz está disponible en English, 繁體中文, 简体中文, Deutsch, Français, Español y Português
(Brasil); sigue el idioma del navegador y se puede cambiar desde la cabecera. Los textos están en
[`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n), un archivo JSON por idioma, con
`en.json` como original. Para agregar un idioma, copia `en.json` a `<code>.json` (una etiqueta BCP 47),
traduce los valores y define `_meta.name` / `_meta.locale`; las claves que no incluyas se muestran en
inglés. Los nombres de los idiomas los proporciona el navegador (`Intl.DisplayNames`).

## Seguridad

- Escucha en `127.0.0.1` de forma predeterminada. El servicio ejecuta herramientas de IA con tu cuenta,
  así que no lo expongas a internet.
- Si lo vinculas a una dirección de la LAN o del bridge de Docker, define `server.token`: la interfaz web
  lo pide una vez, y Bazarr lo envía desde el campo "API key" de Lingarr.
- El proveedor Whisper de Bazarr no puede enviar un token, así que `/asr` solo está protegido por
  `server.allow` (rangos de direcciones privadas de forma predeterminada).

## Motores de traducción

| motor | autenticación | ajuste del modelo | notas |
|---|---|---|---|
| `agy` | inicio de sesión en Antigravity CLI | glob sobre `agy models`, p. ej. `gemini-[0-9]*-hydrogen` + `effort: medium` | borra las conversaciones que crea |
| `claude` | inicio de sesión en Claude Code | `sonnet` / `opus` / `haiku` | `--no-session-persistence`, sin herramientas |
| `codex` | inicio de sesión en Codex CLI | glob sobre `codex debug models` | `--ephemeral`, sandbox de solo lectura |
| `openai` | clave API (archivo o variable de entorno) | cualquier id de `/v1/models` | OpenAI, DeepSeek, Gemini API, OpenRouter, Ollama, LiteLLM |

- Los globs se resuelven a la versión más reciente que coincida. Fija un dígito (`gemini-[0-9]*-neon`, no
  `gemini-*-neon`) para que no coincidan con modelos que no tienen nada que ver.
- `quota_fallback` cambia a motores más baratos cuando uno se queda sin cuota, con un tiempo de espera.
- Las CLI de suscripción solo se manejan a través de sus modos headless oficiales. Si el uso automatizado
  encaja en tu plan es algo entre tú y el proveedor: revisa sus condiciones.

Los subtítulos se envían en lotes numerados (80 subtítulos de forma predeterminada) con un glosario de
nombres creado una vez por archivo. Los nombres elegidos para un episodio se recuerdan para la serie
(`series-glossary.json` en la carpeta de datos, editable) y se reutilizan en los siguientes. Cada línea
traducida también repite las primeras palabras de su línea original, así que un lote en el que el modelo
redistribuyó frases entre subtítulos (todos los subtítulos una línea tarde, algo que una comprobación de
ids no detecta) se vuelve a hacer. Los lotes más grandes son más rápidos, pero hacen más probable esa
redistribución.

- `codex` usa de forma predeterminada el nivel `luna`, que funciona con una cuenta gratuita de ChatGPT.
- La comprobación de líneas solo está activada por defecto para el motor `openai` (`check_alignment: auto`): son los modelos locales y pequeños los que desplazan líneas, y añade alrededor de un 30 % al tiempo de traducción. Usa `on` u `off` para forzarla.
- Servidores locales compatibles con OpenAI: si un modelo pequeño copia el original o rellena su respuesta
  con espacios en blanco, define `json_mode: object`; para los modelos de razonamiento define también `effort: none`.

## Licencia

MIT
