# GN Automação (gerador) para Home Assistant

Integração não oficial para a placa de partida de gerador da GN Automação (GN02), a
mesma do app Android GNPROG. Não tem ligação com a GN Automação. Fala direto com a placa
pela rede local, sem nuvem, usando os mesmos pedidos do app original.

Dois modos, escolhidos na configuração:

- **Direto** (padrão): placa com o firmware da expansão Ethernet. Ela mesma responde HTTP
  pelo conversor serial-Ethernet.
- **Alternativa**: placa com firmware Wi-Fi, que espera um ESP8266 em firmware AT na
  serial. A integração faz, dentro do Home Assistant, o papel do ESP8266 através de um
  conversor serial-Ethernet comum. Testado com USR-TCP232-T2 e firmware gl2001-38.

## O que aparece

Um dispositivo "Gerador", lido a cada 10 s, só com o que a placa informa:

- Bateria (V), horímetro (h), erro, alimentação da carga (rede, gerador ou sem alimentação)
  e firmware
- Ligado, rede externa, carga na rede, resfriamento, modo automático, modo remoto e falha
- Programação ativa (dias e horários), desvio do relógio da placa e tempo de uso desde o
  último abastecimento
- Combustível estimado, se você informar a capacidade do tanque e o consumo nas opções. É
  uma conta sobre o tempo ligado, não um sensor de nível
- Os tempos programáveis, como sensores de diagnóstico e como campos editáveis. Os campos
  vêm **desativados**: ative só os que quiser editar

O modo remoto, a programação, o combustível e os comandos só existem no modo direto.

## Controle remoto

Vem **desligado**. Para liberar: Configurações, Dispositivos e serviços, GN Automação,
Configurar, "Permitir controle remoto". Aparecem os botões ligar, desligar, passar carga para
a rede ou para o gerador, voltar ao automático, mudar para manual, limpar falha, tanque cheio,
acertar relógio e zerar horímetro (este, desativado).

Leia antes de usar:

- **Ligar, desligar ou mudar a carga pelo Home Assistant tira a placa do automático.** Ela
  fica em modo remoto e, segundo o app, o que funcionaria em automático para de funcionar até
  passar por manual e voltar. O botão **Voltar ao automático** faz essa sequência, com a carga
  na rede e o gerador desligado. Vale criar um alerta para `binary_sensor.gerador_modo_remoto`.
- **Em manual o gerador não parte na falta de energia.**
- A página do dispositivo não pede confirmação ao tocar num botão. No painel, use o
  [botão de segurar](#botão-de-segurar).
- Antes de cada comando a integração lê o status e aplica as travas do app: não liga nem
  desliga em resfriamento, não desliga com a casa no gerador, manda um comando por vez e
  nunca repete sozinha um comando de partida.
- Com a casa no gerador, desligar pede dois passos: passar a carga para a rede e desligar. Sem
  luz na rua, o primeiro já apaga a casa. Se o Home Assistant ou a rede local não estiverem num
  nobreak, eles caem junto, e o segundo passo só dá para fazer no painel do gerador.
- Os tempos programáveis (campos desativados) não dependem desta opção.
- O comando do app que deixa a casa sem rede e sem gerador ficou de fora.

A ação `gerador_gn.definir_programacao` grava a partida programada ou o bloqueio. **No
bloqueio o gerador não parte, nem na falta de energia.**

### Botão de segurar

A integração já traz um cartão para o painel que só envia o comando depois de 10 segundos
segurando. Soltar, arrastar o dedo para fora, rolar a tela ou sair do app cancela. Em Editar
painel, Adicionar cartão, procure "GN Automação: botão de segurar". Se não aparecer logo depois
de instalar ou atualizar, recarregue a página ou feche e abra o app. Tudo pode ser ajustado no
editor visual, ou em YAML:

```yaml
type: custom:gerador-gn-hold-button
entity: button.gerador_ligar
name: Ligar gerador
icon: mdi:play
color: green
blocked:
  - entity: binary_sensor.gerador_resfriamento
    state: "on"
    text: O gerador está resfriando. Aguarde
```

| Opção | O que faz |
|---|---|
| `entity` | Botão apertado no fim. Obrigatória |
| `name`, `icon`, `color` | Aparência. Sem `name`, usa o nome da entidade. `color` aceita cor do Home Assistant (`green`) ou do CSS (`"#ff0000"`) |
| `seconds` | Tempo segurando, 1 no mínimo. Padrão: 10 |
| `horizontal` | Ícone ao lado do nome, na altura de um cartão comum |
| `warning` | Aviso fixo embaixo do nome |
| `blocked` | Lista de `entity`, `state` e `text`. Se alguma bater, o botão apaga e o toque só mostra o texto. Entidade que não existe também bloqueia |
| `highlight` | Lista de `entity` e `state`. O ícone só acende se alguma bater |

O cartão protege o painel. Uma automação, a página do dispositivo ou a API continuam apertando
o botão na hora.

### Segurança da rede

A placa fala HTTP sem criptografia, com uma senha de 8 caracteres na URL. Quem estiver na
mesma rede e souber a senha liga o gerador. [Defina uma senha sua](#senha-da-placa), não abra a
porta do conversor para a internet e, se puder, deixe o conversor numa rede separada.

## Senha da placa

**Não use a senha de fábrica, 00000000.** Nas duas placas em que isso foi observado (firmwares
gl2001-38 e Es2020-44), ela funciona como "sem senha": a placa grava como senha nova a primeira
diferente que chegar, mesmo num pedido de leitura. Um pedido que chega cortado pela serial basta.
Já aconteceu: de `00000000*STATUSPAGO&` sobrou `0STATUSPAGO&`, e a senha virou `0STATUSP`.

Com uma senha própria, a placa recusou centenas de senhas erradas sem trocar a dela.

**Placa na senha de fábrica.** Feche o app da GN e, com a rede elétrica presente:

- **Integração ainda não instalada:** adicione já com a senha que você escolheu, 8 letras ou
  números. O primeiro pedido grava essa senha na placa.
- **Integração instalada com 00000000:** use Reconfigurar e digite a senha nova.

Depois, use a mesma senha no app da GN.

**Placa que já tem outra senha.** Não há pedido conhecido que troque a senha pela rede: é preciso
resetar a placa. Apague a entrada da integração antes, senão a próxima leitura grava a senha antiga
de novo.

1. Coloque a alavanca manual/automático em automático.
2. Segure o botão verde da ignição por 20 segundos.
3. Adicione a integração com a senha nova e refaça as opções.

Esse reset foi feito em uma placa só, e os tempos gravados nela continuaram iguais. Em outro quadro
o botão pode ser diferente.

**Se a placa passou a recusar a senha sozinha** (`ERRS&`), ela pode ter gravado um pedaço de um
pedido. Tente zeros seguidos do começo do pedido até dar 8 caracteres, como `0STATUSP`, ou resete a
placa e defina a senha de novo.

## Ligação

| Conversor | Direto | Alternativa |
|---|---|---|
| Modo | TCP Server | TCP Server |
| Porta | 1351 | 1351 |
| Serial | a que a GN indicar (o vídeo deles usa 9600 8N1) | 19200 8N1 |

Para trocar de modo depois (por exemplo, ao atualizar o firmware da placa), use
Reconfigurar na integração: as entidades continuam as mesmas.

No modo alternativo a integração mantém uma única conexão aberta com o conversor. Não deixe outro programa
conectado ao mesmo tempo: com dois clientes a placa recebe respostas em dobro e pode se
comportar mal.

## Instalação

1. HACS, Integrações, menu, Repositórios personalizados: adicione
   `https://github.com/BrunoTCouto/ha-gerador-gn` como Integração.
2. Instale "GN Automação (gerador)" e reinicie o Home Assistant.
3. Configurações, Dispositivos e serviços, Adicionar integração, "GN Automação (gerador)".
   Informe o IP do conversor, a porta e a senha de 8 caracteres da placa. Se ela ainda está com a
   senha de fábrica, leia antes [Senha da placa](#senha-da-placa).

## Protocolo

Todo pedido é `GET /?SENHA*PEDIDO&VALOR`. A placa responde com `Content-Length` e não fecha a
conexão. Senha errada: `ERRS&`. Comando aceito: `CMOK&`. Tempo gravado: `GVOK&`.

| Pedido | O que faz |
|---|---|
| `STATUS&` | Status básico: 1 a 9 tempos, 12 bateria x10, 13 erro, 14 horímetro, 15 carga na rede, 16 ligado, 17 rede externa, 18 resfriamento, 20 automático, 21 firmware |
| `STATUSPAGO&` | Status completo: 1 a 9 tempos, 10 bateria x10, 11 erro, 12 horímetro, 13 carga na rede, 14 ligado, 15 rede externa, 16 resfriamento, 18 automático, 19 firmware, 20 uso desde o abastecimento (dezenas de minutos), 21 remoto, 22 GM10, 24 GM11, 25 GM12 |
| `GMnn&VVVVV` | Grava um tempo (01 a 12) |
| `LIGARGERA&`, `DESLIGARGERA&` | Liga e desliga |
| `CARGAREDE&`, `CARGAGERADOR&` | Passa a carga |
| `MODOAUTOMA&`, `MODOMANUAL&` | Muda o modo |
| `RESETFAL&`, `RESETTAN&`, `ZERARCH&` | Limpa falha, marca tanque cheio, zera horímetro |
| `PROGRAMARELO&` | Lê agenda e relógio: `CONFIGPAGO&`, dias da partida, dias do bloqueio, hora e minuto de bloqueio, partida, desbloqueio e desligamento, dia, mês, ano, semana (domingo = 1), hora, minuto |
| `RECEBEPROG&` | Grava a agenda, na mesma ordem, sem separador (dias com 3 dígitos) |
| `RECEBERELO&` | Acerta o relógio: `DDMMAA`, semana com 2 dígitos, `HHMM` |

Dias: 1 ativa a programação; some domingo 2, segunda 4, terça 8, quarta 16, quinta 32, sexta
64, sábado 128.

A leitura (`STATUSPAGO&` e `PROGRAMARELO&`) e o acerto do relógio (`RECEBERELO&`) foram
conferidos numa placa Es2020-44. Os outros comandos e gravações foram testados só numa placa
simulada.

## Desenvolvimento

```
pip install -r requirements_test.txt
ruff check . && ruff format --check . && mypy custom_components/gerador_gn && pytest
```

Os testes do cartão rodam num Chrome de verdade, sem janela. Sem Chrome na máquina eles são
pulados; na esteira, são obrigatórios.
