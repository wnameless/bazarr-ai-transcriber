# bazarr-ai-transcriber

[English](README.md) | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Español](README.es.md) | **Português (Brasil)**

> A versão em inglês [README.md](README.md) é a referência; esta tradução pode estar desatualizada.

Legendas para os vídeos que ninguém legendou.

Algumas séries e filmes nunca ganham legenda: TV antiga, lançamentos pequenos, qualquer coisa
num idioma que os sites de legendas não cobrem. O Bazarr não encontra nada e o item fica
"faltando" para sempre. Este serviço escuta o áudio na sua própria GPU (Whisper, cerca de 17×
o tempo real num Mac M4), gera legendas no idioma falado e depois pode traduzi-las para o
idioma em que você realmente assiste.

- **Nenhuma legenda em lugar nenhum?** Ele transcreve o áudio localmente; o áudio nunca sai da sua máquina.
- **Quer no seu idioma?** Ele traduz com uma conta de LLM que você já tem
  (as ferramentas de linha de comando do Gemini, Claude ou ChatGPT, ou qualquer API compatível com OpenAI),
  mantendo os nomes consistentes ao longo de uma série inteira.
- **Sem intervenção.** Um preenchimento noturno completa o que ainda estiver faltando depois de alguns
  dias, então as legendas feitas por pessoas sempre têm a primeira chance e substituem as de IA quando aparecem.

Ele se conecta ao [Bazarr](https://www.bazarr.media/) como provedor Whisper e como tradutor;
o Bazarr continua sendo o seu gerenciador de legendas. *Não oficial — sem vínculo com o projeto Bazarr.*

## Como funciona

Ele **não** gerencia legendas por conta própria. O Bazarr continua sendo o único gerenciador de
legendas (quando buscar, nomes de arquivo, histórico, upgrades); este serviço responde a duas APIs
que o Bazarr já usa, mais um preenchimento noturno opcional que aperta os botões do próprio Bazarr por você:

| Configuração no Bazarr | API servida aqui | O que faz |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice: `POST /asr`, `POST /detect-language` | Fala → SRT no idioma original (Whisper large-v3-turbo), re-segmentado em legendas legíveis, com alucinações removidas |
| Subtitles → Translating → **Lingarr** | Lingarr: `POST /api/translate/content` | Traduz uma legenda com um LLM, em lotes com glossário, nomes lembrados por série e uma verificação de que cada linha continua no lugar certo |
| — | preenchimento noturno | Para itens que ainda não têm o seu idioma depois de N dias: pede ao Bazarr para traduzir uma legenda existente ou, antes, buscar uma transcrição do Whisper |

O Bazarr "baixa" a legenda do Whisper como qualquer resultado de provedor, com uma pontuação baixa
fixa, então legendas feitas por pessoas sempre ganham e a substituem quando aparecem. Essa pontuação
baixa também é o motivo de o Bazarr nunca escolhê-la sozinho; é o preenchimento noturno que transforma
"faltando" em "legendado".

## Plataformas

A transcrição usa o [whisper.cpp](https://github.com/ggml-org/whisper.cpp) por padrão: um único
mecanismo para qualquer GPU, pelo backend com que o seu `whisper-cli` foi compilado. Num Mac M4 (Metal),
um episódio de 46 minutos leva cerca de 2,5 minutos (17× o tempo real). O modelo (`large-v3-turbo`, 1,6 GB)
é baixado no primeiro uso.

| | Whisper | Como obter |
|---|---|---|
| macOS (Apple Silicon) | whisper.cpp, Metal | `brew install whisper-cpp` |
| Linux, GPU NVIDIA / AMD / Intel | whisper.cpp compilado com CUDA / ROCm ou Vulkan / Vulkan | pacote da sua distro, ou compile (instalador *em andamento*) |
| Linux, NVIDIA sem compilar | faster-whisper | extra do `pip` `[cuda]` (traz as bibliotecas CUDA; só o driver é necessário) |
| Só CPU | qualquer um | mais lento |
| Docker (Linux) | faster-whisper (CPU / NVIDIA) ou whisper.cpp (CPU / Vulkan) | exemplo da comunidade em [`examples/docker`](examples/docker) |

Os caminhos para NVIDIA/AMD/Intel foram escritos conforme a especificação, mas ainda não foram testados
em hardware real — relatos são bem-vindos.

## Instalação

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

O `install.sh` funciona no macOS e no Linux, instala o [uv](https://docs.astral.sh/uv/) se necessário
e roda o serviço em segundo plano: um agente launchd no macOS (inicia no login), um serviço de usuário
systemd no Linux (com linger, para iniciar no boot sem ninguém fazer login). Rodá-lo de novo é como
você atualiza ou muda as respostas; o arquivo de configuração nunca é sobrescrito.

Opções de mecanismo Whisper (o instalador detecta a GPU e sugere uma):

| `--whisper` | para | observações |
|---|---|---|
| `whisper.cpp` | macOS (Metal), ou qualquer máquina que já tenha `whisper-cli` | macOS: oferece `brew install whisper-cpp` |
| `faster-whisper-cuda` | Linux + NVIDIA | só pip, precisa apenas do driver NVIDIA |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD ou Intel / AMD ROCm | compila o whisper.cpp em `~/.local/bin` ([`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)) |
| `faster-whisper` | só CPU | cerca de 3× o tempo real em 9 núcleos de CPU; o whisper.cpp na CPU fez cerca de 1,4× |
| `skip` | só tradução | |

Depois abra <http://127.0.0.1:6769/>: numa instalação nova, o **Assistente** de configuração abre sozinho.

1. **Bazarr**: URL + chave de API, testadas na hora (a chave vai para um arquivo com chmod 600, não para a configuração).
2. **Whisper**: verifica o `whisper-cli`, baixa o modelo mostrando o progresso, faz uma execução de teste
   e mostra qual backend ele realmente usa (por exemplo "Apple GPU (Metal)", "NVIDIA GPU (CUDA)" ou um aviso de CPU).
3. **Mecanismo de tradução**: escolha agy / claude / codex / uma API compatível com OpenAI e traduza duas
   linhas de teste, o que comprova o login, o nome do modelo e a cota de uma vez.
4. **Apontar o Bazarr para cá**: descobre a URL que o Bazarr deve usar (`host.docker.internal` a partir de um
   contêiner do Docker Desktop / OrbStack, a bridge do Docker no Linux, o endereço da LAN/VPN quando o Bazarr
   está em outra máquina; nunca um endereço público), ativa o provedor Whisper e o tradutor Lingarr do Bazarr
   com essa URL e define o idioma de destino e o horário do preenchimento noturno. Se este serviço precisar
   escutar além do localhost, ele pode fazer essa troca, criar um token e se reiniciar.

O serviço escuta na porta 6769 (ao lado da 6767 do Bazarr). O provedor Whisper do Bazarr sugere `http://127.0.0.1:9000`, a porta do antigo whisper-asr-webservice; a última etapa do assistente preenche o endereço certo para você.

## Atualizações

O serviço verifica as **GitHub Releases** deste repositório a cada 12 horas (`update.check`; só releases
com tag, nunca a ponta do branch) e mostra as novas na interface web com as notas. Numa cópia instalada
com `install.sh` cujo checkout git não tem alterações locais, o aviso tem um botão **Atualizar**: ele faz
checkout da tag da release, roda de novo `./install.sh --yes` (com as mesmas respostas de antes) e espera
o serviço voltar na nova versão, e **volta** para o checkout anterior se isso não acontecer. O progresso e
o log ficam na pasta de dados (`update.json`, `update.json.log`).

Manualmente: `git fetch --tags && git checkout <tag> && ./install.sh --yes`.
Instalações via Docker ou outras só recebem o aviso; atualize-as do mesmo jeito que instalou.

## Interface web e configuração

<http://127.0.0.1:6769/> — tarefas em execução com progresso, status dos mecanismos e da reserva, a
fila do preenchimento noturno (Executar agora / Pausar / Processar agora / Ignorar), histórico e uma aba
**Configurações**.

O arquivo de configuração (`~/.config/bazarr-ai-transcriber/config.yaml`, veja
[`config.example.yaml`](config.example.yaml)) é a referência. A aba Configurações edita esse mesmo
arquivo no lugar, mantendo os comentários, então editar à mão continua funcionando; um salvamento feito
a partir de uma cópia desatualizada do arquivo é recusado em vez de sobrescrevê-lo. As alterações salvas
valem sem reiniciar (exceto `server.*`).

Toda configuração também pode ser definida por variável de ambiente — `BAT_HOST`, `BAT_PORT`, `BAT_TOKEN`,
`BAT_DATA_DIR`, `BAT_CONFIG`, ou `BAT__<section>__<key>=<yaml>` para todo o resto
(`BAT__translate__engine=openai`). Elas têm prioridade sobre o arquivo e aparecem como bloqueadas na interface.

A interface está disponível em English, 繁體中文, 简体中文, Deutsch, Français, Español e Português
(Brasil); ela segue o idioma do navegador e pode ser trocada no cabeçalho. Os textos ficam em
[`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n), um arquivo JSON por idioma, com `en.json`
como origem. Para adicionar um idioma, copie `en.json` para `<code>.json` (uma tag BCP 47), traduza os
valores e defina `_meta.name` / `_meta.locale`; as chaves que você deixar de fora caem no inglês. Os nomes
dos idiomas vêm do navegador (`Intl.DisplayNames`).

## Segurança

- Escuta em `127.0.0.1` por padrão. O serviço roda ferramentas de IA com a sua conta, então não o
  exponha à internet.
- Se você o vincular a um endereço da LAN / da bridge do Docker, defina `server.token`: a interface web
  pede o token uma vez, e o Bazarr o envia pelo campo "API key" do Lingarr.
- O provedor Whisper do Bazarr não consegue enviar token, então `/asr` é protegido apenas por
  `server.allow` (faixas de endereços privados por padrão).

## Mecanismos de tradução

| mecanismo | autenticação | configuração do modelo | observações |
|---|---|---|---|
| `agy` | login do Antigravity CLI | glob sobre `agy models`, por exemplo `gemini-[0-9]*-hydrogen` + `effort: medium` | apaga as conversas que cria |
| `claude` | login do Claude Code | `sonnet` / `opus` / `haiku` | `--no-session-persistence`, sem ferramentas |
| `codex` | login do Codex CLI | glob sobre `codex debug models` | `--ephemeral`, sandbox somente leitura |
| `openai` | chave de API (arquivo ou variável de ambiente) | qualquer id de `/v1/models` | OpenAI, DeepSeek, Gemini API, OpenRouter, Ollama, LiteLLM |

- Os globs resolvem para a versão mais nova que corresponder. Fixe um dígito (`gemini-[0-9]*-neon`, não
  `gemini-*-neon`) para que não correspondam a modelos sem relação.
- `quota_fallback` muda para mecanismos mais baratos quando um fica sem cota, com um tempo de espera.
- As CLIs de assinatura só são acionadas pelos seus modos headless oficiais. Se o uso por script cabe no
  seu plano é assunto entre você e o provedor — confira os termos deles.

As legendas são enviadas em lotes numerados (80 legendas por padrão) com um glossário de nomes montado
uma vez por arquivo. Os nomes escolhidos para um episódio são lembrados para a série
(`series-glossary.json` na pasta de dados, editável) e reutilizados nos próximos. Cada linha traduzida
também repete as primeiras palavras da linha de origem, então um lote em que o modelo redistribuiu frases
entre legendas (cada legenda uma linha atrasada, o que uma verificação de ids não pega) é refeito. Lotes
maiores são mais rápidos, mas tornam essa redistribuição mais provável.

- `codex` usa por padrão o nível `luna`, que funciona com uma conta gratuita do ChatGPT.
- A verificação de linhas só fica ativada por padrão no mecanismo `openai` (`check_alignment: auto`): são os modelos locais e pequenos que deslocam linhas, e ela acrescenta cerca de 30% ao tempo de tradução. Use `on` ou `off` para forçá-la.
- Servidores locais compatíveis com OpenAI: se um modelo pequeno copia o original ou enche a resposta de
  espaços em branco, defina `json_mode: object`; para modelos de raciocínio, defina também `effort: none`.

## Licença

MIT
