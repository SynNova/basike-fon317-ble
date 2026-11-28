# Basike FON-317 sem dongle

Ponte de áudio para usar o headset **Basike Ba-FON317 (Boreas V2)** no Windows quando o receptor USB original se perdeu. O computador envia som estéreo ao fone e recebe o microfone ao mesmo tempo, pelo Bluetooth Low Energy (BLE) do notebook.

**Antes de instalar:** a ponte depende do firmware experimental **v23** no fone. O firmware de fábrica usa outro protocolo no modo 2,4 GHz. Instalar o Python ou parear o fone nas configurações do Windows, por si só, não habilita a ponte. A adaptação foi testada em uma unidade com chip Jieli JL701N/BR28 e flash Puya de 1 MiB. As alterações de firmware estão disponíveis em código-fonte. [Notas do firmware](firmware/README.md)

## O que funcionou no aparelho testado

| Recurso | Resultado |
| --- | --- |
| Som do PC | Dois canais independentes, SBC a 48 kHz e 330 kbit/s |
| Microfone simultâneo | Um canal, SBC a 48 kHz e aproximadamente 96 kbit/s |
| Verificação do estéreo | Tom de 440 Hz à esquerda e 880 Hz à direita. O fone aceitou 2.250 quadros em seis segundos, sem descartes nessa janela |
| Atraso pelo caminho direto | Medianas entre 273 e 285 ms **de ida e volta**, do áudio do PC até o retorno captado pelo microfone. O atraso só de reprodução não foi medido |

A saída direta foi a mais estável no notebook de teste. Durante o uso de um jogo, o áudio pelo FxSound apresentou estalos intermitentes. Na mesma máquina, o usuário confirmou que eles cessaram ao voltar à saída direta. A medida de latência e esse resultado dependem do computador, dos drivers e da carga do sistema.

## Como o áudio chega aos aplicativos

| Sentido | Caminho no Windows |
| --- | --- |
| Ouvir | Jogo ou aplicativo → **Steam Streaming Speakers** → captura WASAPI pela ponte → BLE → fone |
| Falar | Microfone do fone → BLE → ponte → **CABLE Input** → **CABLE Output**, selecionado como microfone no aplicativo |

Steam Streaming Speakers é a saída virtual usada nesta configuração. O som chega ao fone enquanto a ponte está aberta. O VB-CABLE fornece o par de dispositivos usado para entregar a voz ao Discord e a outros aplicativos. O FxSound é opcional. [VB-CABLE](https://vb-audio.com/Cable/)

## Executar no Windows

1. Use um notebook ou adaptador com BLE e um FON-317 com a v23 compatível. Para reproduzir a configuração testada, disponibilize **Steam Streaming Speakers** e instale o **VB-CABLE**. Configure os dispositivos virtuais usados pela ponte em **2 canais, 48.000 Hz**. A voz captada no fone continua mono.
2. Com **Python 3.14 de 64 bits** instalado, abra o PowerShell na pasta que contém este README e prepare o ambiente. O último comando lista os dispositivos disponíveis no seu Windows.

   ```powershell
   py -3.14 -m venv .venv-ble
   .\.venv-ble\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv-ble\Scripts\python.exe scripts\audio_basike.py --listar
   ```

3. No jogo ou no Windows, selecione **Steam Streaming Speakers** como saída e **CABLE Output** como microfone. Para testar o caminho direto, mantenha o FxSound fechado.
4. Ligue o fone no modo modificado. No aparelho testado, segurar o botão do microfone alterna os modos. O modo usado pela ponte anuncia **“ligado”**. Execute **Ligar Basike.cmd** e mantenha sua janela aberta. Para encerrar, execute **Parar ponte Basike.cmd**.

Se a sua saída virtual tem outro nome, use o nome exibido por `--listar` no comando abaixo. Escolha uma saída dedicada se quiser evitar que o áudio também toque nos alto-falantes do PC. Para usar somente a reprodução, omita `--destino-mic`.

```powershell
.\.venv-ble\Scripts\python.exe scripts\audio_basike.py --saida-apps "Steam Streaming Speakers" --destino-mic "CABLE Input"
```

A busca reconhece os nomes `Ba-FON317` e `Ba-FON317-MOD`. Se houver mais de uma unidade por perto, defina a variável de ambiente `BASIKE_BLE_ADDRESS` com o endereço do **seu** fone antes de iniciar a ponte.

## Diagnóstico

- **O fone anuncia “conexão BT”, mas a ponte fica aguardando.** Alterne para o modo que anuncia “ligado”. A ponte procura o serviço BLE da v23.
- **Você ouve, mas ninguém escuta sua voz.** Confira o par do VB-CABLE. A ponte escreve em **CABLE Input**, e o aplicativo deve usar **CABLE Output** como entrada.
- **O som estala.** Repita o trecho pela saída direta. Para comparar o processamento do FxSound, configure sua saída como Steam Streaming Speakers e use [o teste de continuidade](scripts/pipocos_basike.py). Ele toca dois tons e procura impulsos, quedas e saturação antes e depois do efeito. Um impulso detectado pode precisar de confirmação auditiva.
- **Quer medir o atraso no seu PC?** [O teste de latência](scripts/latencia_basike.py) emite sete pulsos. Ele espera **FxSound Speakers** e **CABLE Output** como dispositivos padrão e o microfone do próprio fone perto de uma concha. O resultado inclui a ida, a captura e a volta.
- **Quer conferir os canais no fone?** Com a ponte encerrada e o FFmpeg no PATH, execute `.\.venv-ble\Scripts\python.exe scripts\ble_probe.py 25 6 --estereo`. Esse teste usa a conexão BLE diretamente e lê os contadores do decodificador.

## Contribuir

Se testar outra unidade, abra uma issue com o modelo e a revisão, a versão do Windows, o adaptador Bluetooth, a rota de áudio e o resultado observado. Para estalos, ajuda saber se o mesmo trecho falha de novo e se isso também ocorre na saída direta. Endereços Bluetooth, dados de pareamento e cópias completas da memória do aparelho devem ficar fora de issues e anexos públicos.

Projeto comunitário independente. As contribuições originais deste projeto usam a [licença MIT](LICENSE). O SDK, os drivers e os aplicativos citados mantêm seus próprios termos.
