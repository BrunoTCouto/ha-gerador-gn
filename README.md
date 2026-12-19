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

Um dispositivo "Gerador" com:

- Bateria (V), horímetro (h), erro, alimentação da carga (rede, gerador ou sem alimentação)
  e firmware
- Fase do ciclo: em espera, partida, aquecendo, ligado, rede voltou, resfriando, em teste,
  sem rede (manual) ou alarme. A fase é deduzida das saídas do status, lido a cada 10 s
- Ligado, rede externa, carga na rede, resfriamento, modo automático e falha
- Os 9 tempos programáveis da tela "CONF. GERADOR" do app, como sensores de diagnóstico
- Os mesmos 9 tempos como campos editáveis (GM01 a GM09). Eles vêm **desativados**: ative
  só os que quiser editar. A gravação ainda não foi testada numa placa real.

Ligar e desligar o gerador, modo automático/manual, reset de falha e agenda só existem no
app pago e não estão aqui.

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
comportar mal (num teste ela passou a aceitar outra senha).

## Instalação

1. HACS, Integrações, menu, Repositórios personalizados: adicione
   `https://github.com/BrunoTCouto/ha-gerador-gn` como Integração.
2. Instale "GN Automação (gerador)" e reinicie o Home Assistant.
3. Configurações, Dispositivos e serviços, Adicionar integração, "GN Automação (gerador)".
   Informe o IP do conversor, a porta e a senha de 8 caracteres da placa.

## Protocolo

- Status: `GET /?SENHA*STATUS&`. A resposta tem `STATUS&` e os campos separados por `*`
  (1 a 9 tempos, 12 bateria x10, 13 erro, 14 horímetro, 15 carga na rede, 16 gerador
  ligado, 17 rede externa, 18 resfriamento, 20 modo automático, 21 firmware). Senha errada
  responde `ERRS&`.
- Gravar tempo: `GET /?SENHA*GM0n&VVVVV` (n de 1 a 9, valor de 1 a 250 com 5 dígitos).
  Sucesso responde `GVOK&`.
